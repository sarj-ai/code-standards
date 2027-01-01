from __future__ import annotations

import ast
from dataclasses import dataclass
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._class_uses import may_be_subclassed_elsewhere
from sarj_python_lint.rules._exports import mentions_dunder_all
from sarj_python_lint.rules._imports import TYPING_SOURCES


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex


_PATH = "app/lifecycle.py"
_BAD = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        raise NotImplementedError\n\n"
    "    def stats(self) -> dict[str, int]: ...\n"
)
_PRIVATE_BAD = (
    "from typing import Protocol\n\n\nclass _ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        raise NotImplementedError\n\n"
    "    def stats(self) -> dict[str, int]: ...\n\n\n"
    "async def warm(pool: _ConnectionPool) -> None:\n    await pool.open()\n"
)
_PRIVATE_FIXED = (
    "from typing import Protocol\n\n\nclass _ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        ...\n\n"
    "    def stats(self) -> dict[str, int]: ...\n\n\n"
    "async def warm(pool: _ConnectionPool) -> None:\n    await pool.open()\n"
)
_ALL_RAISING = (
    "from typing import Protocol\n\n\nclass ConnectionPool(Protocol):\n"
    "    async def open(self) -> None:\n        raise NotImplementedError\n\n"
    "    async def close(self) -> None:\n        raise NotImplementedError\n"
)
_ABC = (
    "from abc import ABC, abstractmethod\n\n\nclass ConnectionPool(ABC):\n"
    "    @abstractmethod\n    async def open(self) -> None: ...\n\n"
    "    @abstractmethod\n    async def close(self) -> None: ...\n"
)

_REFLECTIVE_NAMES: Final = frozenset(
    {
        "globals",
        "locals",
        "vars",
        "eval",
        "exec",
        "getattr",
        "setattr",
        "delattr",
        "__import__",
        "get_type_hints",
        "get_annotations",
        "annotationlib",
    }
)
_REFLECTIVE_ATTRS: Final = _REFLECTIVE_NAMES | frozenset(
    {
        "__subclasses__",
        "__dict__",
        "__annotations__",
        "getmembers",
    }
)
_REFLECTIVE_MODULES: Final = frozenset({"builtins", "annotationlib"})
_INERT_METHOD_DECORATORS: Final = frozenset({"property", "classmethod", "staticmethod"})
_INERT_QUALIFIED_DECORATORS: Final = frozenset(
    {
        "abc.abstractmethod",
        "typing.overload",
        "typing_extensions.overload",
    }
)
_RUNTIME_CLASS_DUNDERS: Final = frozenset({"__class_getitem__", "__init_subclass__", "__mro_entries__"})


@dataclass(frozen=True, slots=True)
class _RaisingMethod:
    owner: ast.ClassDef
    method: ast.FunctionDef | ast.AsyncFunctionDef
    statement: ast.Raise
    advice: str


@dataclass(frozen=True, slots=True)
class _LineTokens:
    comment_lines: frozenset[int]
    semicolon_lines: frozenset[int]


@final
class NoRaisingProtocolMethod(Rule):
    id = "no-raising-protocol-method"
    code = "SARJ752"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Give Protocol methods an ellipsis body instead of raising NotImplementedError.",
        rationale=(
            "Implementations can satisfy a Protocol by shape. Explicit subclasses can inherit its method bodies, "
            "so a raising body can defer an incomplete implementation's failure until call time."
        ),
        remediation=(
            "Check explicit subclasses before replacing a raising body with `...`. When implementations are meant to inherit, "
            "make it an ABC whose methods are decorated with abc.abstractmethod, which is the preferred form when "
            "every method is unimplemented."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Checks methods defined directly in a class with typing.Protocol among its bases whose body, after an "
                "optional docstring, is one raise of the unshadowed builtin NotImplementedError, bare or called with any "
                "arguments."
            ),
            (
                "Public Protocols stay diagnostic-only: explicit subclasses, including those defined in other files, "
                "can inherit the raising body, and replacing it with `...` makes inherited calls return None."
            ),
            (
                "Safe autofix replaces a single-line `raise NotImplementedError(...)` body with `...` only on "
                "undecorated private module-level Protocols (`_Name`, not `__dunder__`) with only Protocol/Generic "
                "bases that are not exported in `__all__`, not rebound or mutated, not subclassed in this or another "
                "file, and referenced solely in type annotations. Modules with wildcard imports, dynamic "
                "namespace or reflective access (`getattr`, `vars`, `__subclasses__`, annotation introspection), "
                "custom method decorators, multiline raises, raises that read an imported name, comments on the raise line, or semicolon neighbors "
                "remain diagnostic-only."
            ),
            (
                "The rule does not convert a Protocol into an ABC: whether implementations should inherit is a design "
                "choice, so the message recommends it only when every method of the class raises."
            ),
        ),
        examples={
            "raising-protocol-method": RuleExample(
                title="A public Protocol method raises NotImplementedError",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "private-raising-protocol-method": RuleExample(
                scenario="private-protocol",
                title="A private annotation-only Protocol method raises NotImplementedError",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _PRIVATE_BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
                fixed_files={_PATH: _PRIVATE_FIXED},
            ),
            "private-protocol-ellipsis": RuleExample(
                scenario="private-protocol",
                title="The private Protocol method uses an ellipsis body",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _PRIVATE_FIXED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "all-methods-raise": RuleExample(
                title="Every Protocol method raises NotImplementedError",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _ALL_RAISING},
                focus_path=_PATH,
                expected_count=2,
                public=False,
            ),
            "abstract-base-class": RuleExample(
                title="Implementations inherit an ABC with abstract methods",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _ABC},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        candidates = _raising_candidates(context, self.code)
        if not candidates:
            return []
        module_safe = _module_allows_autofix(context)
        tokens = _scan_line_tokens(context.source) if module_safe else None
        class_fixable: dict[int, bool] = {}
        diagnostics: list[Diagnostic] = []
        for item in candidates:
            if module_safe and id(item.owner) not in class_fixable:
                class_fixable[id(item.owner)] = _protocol_is_fixable(item.owner, context)
            fixes = (
                _build_fix(item.method, item.statement, context, tokens)
                if module_safe and class_fixable[id(item.owner)]
                else ()
            )
            diagnostics.append(
                Diagnostic(
                    path=context.path,
                    line=item.statement.lineno,
                    col=item.statement.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=f"Protocol method `{item.owner.name}.{item.method.name}` raises NotImplementedError; {item.advice}.",
                    fixes=fixes,
                )
            )
        return diagnostics


def _raising_candidates(context: PythonFileContext, code: str) -> list[_RaisingMethod]:
    symbols = context.symbol_source
    if "Protocol" not in symbols or "NotImplementedError" not in symbols or context.tree is None or context.generated:
        return []
    imports = context.imports
    if not imports.builtin_is_unshadowed("NotImplementedError"):
        return []
    return [
        item
        for node in context.nodes(ast.ClassDef)
        if any(_is_protocol(base, imports) for base in node.bases)
        for item in _raising_methods(node)
        if not context.suppressions.is_suppressed(item.statement.lineno, code)
    ]


def _raising_methods(node: ast.ClassDef) -> list[_RaisingMethod]:
    methods = [item for item in node.body if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)]
    raising = [(method, statement) for method in methods if (statement := _raising_statement(method))]
    advice = (
        "use `...`, or make it an ABC with abc.abstractmethod since no method is implemented"
        if len(raising) == len(methods)
        else "use `...` as the body of a structural method"
    )
    return [_RaisingMethod(node, method, statement, advice) for method, statement in raising]


def _is_protocol(base: ast.expr, imports: ImportIndex) -> bool:
    match base:
        case ast.Subscript(value=target) | target:
            return imports.resolves(target, sources=TYPING_SOURCES, symbol="Protocol")


def _raising_statement(method: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.Raise | None:
    body = method.body
    match body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            body = rest
        case _:
            pass
    match body:
        case [
            ast.Raise(
                exc=ast.Name(id="NotImplementedError") | ast.Call(func=ast.Name(id="NotImplementedError")), cause=None
            ) as statement
        ]:
            return statement
        case _:
            return None


def _module_allows_autofix(context: PythonFileContext) -> bool:
    if context.has_wildcard_import or context.dynamic_namespace:
        return False
    return not any(
        _is_reflective_node(node) for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom)
    )


def _is_reflective_node(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _REFLECTIVE_NAMES
        case ast.Attribute(attr=attr):
            return attr in _REFLECTIVE_ATTRS
        case ast.Import(names=aliases):
            return any(
                alias.name.partition(".")[0] in _REFLECTIVE_MODULES or alias.asname in _REFLECTIVE_NAMES
                for alias in aliases
            )
        case ast.ImportFrom(module=module, names=aliases):
            return (module is not None and module.partition(".")[0] in _REFLECTIVE_MODULES) or any(
                alias.name in _REFLECTIVE_ATTRS or alias.asname in _REFLECTIVE_NAMES for alias in aliases
            )
        case _:
            return False


def _protocol_is_fixable(node: ast.ClassDef, context: PythonFileContext) -> bool:
    tree = context.tree
    if (
        tree is None
        or not _is_private_module_protocol(node, tree, context)
        or not _has_plain_protocol_bases(node, context)
        or _dunder_all_blocks(node.name, context)
        or not _binding_is_closed(node, tree, context)
    ):
        return False
    if (project := context.session.project) is None:
        return not may_be_subclassed_elsewhere(node.name, context)
    unit = project.unit(context.path)
    return unit is not None and not project.may_be_subclassed(unit, node.name)


def _is_private_module_protocol(node: ast.ClassDef, tree: ast.Module, context: PythonFileContext) -> bool:
    return (
        context.parents.get(node) is tree
        and node.name.startswith("_")
        and not node.name.startswith("__")
        and not node.decorator_list
        and not node.keywords
    )


def _has_plain_protocol_bases(node: ast.ClassDef, context: PythonFileContext) -> bool:
    return all(_is_protocol(base, context.imports) or _is_generic(base, context.imports) for base in node.bases)


def _is_generic(base: ast.expr, imports: ImportIndex) -> bool:
    match base:
        case ast.Subscript(value=target) | target:
            return imports.resolves(target, sources=TYPING_SOURCES, symbol="Generic")


def _binding_is_closed(node: ast.ClassDef, tree: ast.Module, context: PythonFileContext) -> bool:
    if not _is_unrebound_binding(node, tree, context) or any(
        attr.attr == node.name for attr in context.nodes(ast.Attribute)
    ):
        return False
    return all(_is_annotation_reference(read, context) for read in context.binding_inventory.reads.get(node.name, ()))


def _is_unrebound_binding(node: ast.ClassDef, tree: ast.Module, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    return (
        inventory.bindings.get(tree, {}).get(node.name) == (node,)
        and node.name not in inventory.mutated
        and node.name not in inventory.external_bindings
        and node.name not in context.type_parameter_names
        and all(bindings.get(node.name, ()) in {(), (node,)} for bindings in inventory.bindings.values())
    )


def _is_annotation_reference(node: ast.Name, context: PythonFileContext) -> bool:
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None:
        match parent:
            case ast.arg(annotation=target) | ast.AnnAssign(annotation=target) if target is child:
                return True
            case ast.FunctionDef(returns=target) | ast.AsyncFunctionDef(returns=target) if target is child:
                return True
            case ast.Subscript() | ast.Tuple() | ast.List() | ast.BinOp(op=ast.BitOr()):
                child = parent
            case _:
                return False
    return False


def _dunder_all_blocks(name: str, context: PythonFileContext) -> bool:
    tree = context.tree
    if tree is None:
        return True
    if not mentions_dunder_all(tree):
        return False
    if _has_non_name_dunder_all_binding(context):
        return True
    exported: set[str] = set()
    for node in context.nodes(ast.Name):
        if node.id != "__all__":
            continue
        if (items := _static_dunder_all_items(node, tree, context)) is None:
            return True
        exported.update(items)
    return name in exported


def _has_non_name_dunder_all_binding(context: PythonFileContext) -> bool:
    for node in context.nodes(
        ast.Global,
        ast.Nonlocal,
        ast.alias,
        ast.FunctionDef,
        ast.AsyncFunctionDef,
        ast.ClassDef,
        ast.arg,
        ast.ExceptHandler,
        ast.MatchAs,
        ast.MatchStar,
        ast.MatchMapping,
    ):
        match node:
            case ast.Global(names=names) | ast.Nonlocal(names=names) if "__all__" in names:
                return True
            case ast.alias() if (node.asname or node.name).partition(".")[0] == "__all__":
                return True
            case (
                (ast.FunctionDef(name="__all__") | ast.AsyncFunctionDef(name="__all__") | ast.ClassDef(name="__all__"))
                | (ast.arg(arg="__all__") | ast.ExceptHandler(name="__all__"))
                | (ast.MatchAs(name="__all__") | ast.MatchStar(name="__all__") | ast.MatchMapping(rest="__all__"))
            ):
                return True
            case _:
                pass
    return False


def _static_dunder_all_items(node: ast.Name, tree: ast.Module, context: PythonFileContext) -> frozenset[str] | None:
    if (parent := context.parents.get(node)) is None:
        return None
    if context.parents.get(parent) is tree:
        return _static_dunder_all_assignment(node, parent)
    return _static_dunder_all_call(node, parent, tree, context)


def _static_dunder_all_assignment(node: ast.Name, parent: ast.AST) -> frozenset[str] | None:
    match parent:
        case ast.Assign(targets=[target], value=value) if target is node:
            return _static_string_sequence(value)
        case ast.AnnAssign(target=target, value=value) if target is node:
            return frozenset() if value is None else _static_string_sequence(value)
        case ast.AugAssign(target=target, op=ast.Add(), value=value) if target is node:
            return _static_string_sequence(value)
        case _:
            return None


def _static_dunder_all_call(
    node: ast.Name, parent: ast.AST, tree: ast.Module, context: PythonFileContext
) -> frozenset[str] | None:
    if not isinstance(parent, ast.Attribute) or parent.value is not node:
        return None
    call = context.parents.get(parent)
    expr = context.parents.get(call) if isinstance(call, ast.Call) else None
    if not isinstance(expr, ast.Expr) or context.parents.get(expr) is not tree:
        return None
    match call:
        case ast.Call(func=func, args=[ast.Constant(value=str() as item)], keywords=[]) if (
            func is parent and parent.attr == "append"
        ):
            return frozenset({item})
        case ast.Call(func=func, args=[value], keywords=[]) if func is parent and parent.attr == "extend":
            return _static_string_sequence(value)
        case _:
            return None


def _static_string_sequence(node: ast.expr) -> frozenset[str] | None:
    if not isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return None
    items: list[str] = []
    for element in node.elts:
        if not isinstance(element, ast.Constant) or not isinstance(element.value, str):
            return None
        items.append(element.value)
    return frozenset(items)


def _scan_line_tokens(source: str) -> _LineTokens | None:
    comment_lines: set[int] = set()
    semicolon_lines: set[int] = set()
    try:
        for token in tokenize.generate_tokens(StringIO(source, newline="").readline):
            if token.type == tokenize.COMMENT:
                comment_lines.add(token.start[0])
            elif token.type == tokenize.OP and token.string == ";":
                semicolon_lines.add(token.start[0])
    except IndentationError, tokenize.TokenError:
        return None
    return _LineTokens(frozenset(comment_lines), frozenset(semicolon_lines))


def _build_fix(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    statement: ast.Raise,
    context: PythonFileContext,
    tokens: _LineTokens | None,
) -> tuple[Fix, ...]:
    if (
        tokens is None
        or not _method_allows_autofix(method, context)
        or not _statement_is_replaceable(statement, tokens, context)
        or statement.end_lineno is None
        or statement.end_col_offset is None
    ):
        return ()
    return (
        Fix(
            "Replace raising Protocol method body with `...`",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (
                TextEdit(
                    statement.lineno,
                    statement.col_offset + 1,
                    statement.end_lineno,
                    statement.end_col_offset + 1,
                    "...",
                ),
            ),
        ),
    )


def _method_allows_autofix(method: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return method.name not in _RUNTIME_CLASS_DUNDERS and all(
        _inert_method_decorator(decorator, context) for decorator in method.decorator_list
    )


def _statement_is_replaceable(statement: ast.Raise, tokens: _LineTokens, context: PythonFileContext) -> bool:
    return (
        statement.lineno == statement.end_lineno
        and statement.lineno not in tokens.comment_lines
        and statement.lineno not in tokens.semicolon_lines
        and not _reads_an_import(statement, context)
    )


def _reads_an_import(statement: ast.Raise, context: PythonFileContext) -> bool:
    imported = {
        alias.asname or alias.name.partition(".")[0]
        for node in context.nodes(ast.Import, ast.ImportFrom)
        for alias in node.names
    }
    return any(isinstance(node, ast.Name) and node.id in imported for node in walk_ast(statement))


def _inert_method_decorator(decorator: ast.expr, context: PythonFileContext) -> bool:
    match decorator:
        case ast.Name(id=name) if name in _INERT_METHOD_DECORATORS:
            return (
                context.imports.builtin_is_unshadowed(name) and context.resource_provenance.builtin_namespace_untouched
            )
        case ast.Call():
            return False
        case _:
            return context.imports.resolved_qualified_name(decorator) in _INERT_QUALIFIED_DECORATORS
