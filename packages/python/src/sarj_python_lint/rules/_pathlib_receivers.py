import ast
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import enclosing_scope, self_field


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._runtime_names import RuntimeNames


_PATHLIB = frozenset({"pathlib"})
_CONSTRUCTORS = frozenset({"pathlib.Path", "pathlib.Path.cwd", "pathlib.Path.home", "importlib.resources.files"})
_PATH_ATTRIBUTES = frozenset({"parent", "parents"})
_RUFF_REPORTED = frozenset({"absolute", "expanduser", "resolve"})
_PATH_METHODS = _RUFF_REPORTED | {"glob", "iterdir", "joinpath", "rglob", "with_name", "with_suffix"}


@final
class PathReceivers:
    def __init__(self, context: PythonFileContext, names: RuntimeNames) -> None:
        self._context = context
        self._names = names

    def is_path(self, node: ast.expr | None, seen: frozenset[ast.AST] = frozenset()) -> bool:
        match node:
            case ast.Name():
                declarations = self._names.declarations(node)
                return bool(declarations) and all(
                    item in seen or self._declares_path(item, seen | {item}) for item in declarations
                )
            case ast.BinOp(left=value) | ast.Subscript(value=value):
                return self.is_path(value, seen)
            case ast.BoolOp(values=values):
                return all(self.is_path(value, seen) for value in values)
            case ast.Attribute(value=value, attr=name) if name in _PATH_ATTRIBUTES:
                return self.is_path(value, seen)
            case ast.Attribute():
                return self._is_path_field(node, seen)
            case ast.Call(func=ast.Name(id="sorted"), args=[value, *_]):
                return self.is_path(value, seen)
            case ast.ListComp(elt=value) | ast.GeneratorExp(elt=value):
                return self.is_path(value, seen)
            case ast.Call(func=function) if self._returns_path(function):
                return True
            case ast.Call(func=function):
                return self._names.imported_qualified(function) in _CONSTRUCTORS or (
                    isinstance(function, ast.Attribute)
                    and function.attr in _PATH_METHODS
                    and self.is_path(function.value, seen)
                )
            case _:
                return False

    def ruff_reports(self, receiver: ast.expr) -> bool:
        if any(isinstance(node, ast.Attribute) and node.attr in _RUFF_REPORTED for node in walk(receiver)):
            return True
        match receiver:
            case ast.Call(func=function):
                return self._names.imported_qualified(function) == "pathlib.Path"
            case ast.Name():
                pass
            case _:
                return False
        earlier = [item for item in self._names.declarations(receiver) if _line(item) <= receiver.lineno]
        match earlier:
            case [ast.arg(annotation=annotation)]:
                return not isinstance(annotation, ast.Constant)
            case [ast.Name() as target]:
                declaration = self._context.parents.get(target)
                if isinstance(declaration, ast.AnnAssign):
                    return not isinstance(declaration.annotation, ast.Constant)
                return (
                    isinstance(declaration, ast.Assign | ast.NamedExpr)
                    and isinstance(declaration.value, ast.Call)
                    and self._names.imported_qualified(declaration.value.func) == "pathlib.Path"
                )
            case _:
                return False

    def _declares_path(self, declaration: ast.AST, seen: frozenset[ast.AST]) -> bool:
        if isinstance(declaration, ast.arg):
            return self._mentions_path(declaration.annotation)
        match self._context.parents.get(declaration):
            case ast.AnnAssign(annotation=annotation):
                return self._mentions_path(annotation)
            case (
                ast.Assign(value=value)
                | ast.NamedExpr(value=value)
                | ast.For(iter=value)
                | ast.comprehension(iter=value)
            ):
                return self.is_path(value, seen)
            case _:
                return False

    def _returns_path(self, function: ast.expr) -> bool:
        match self._names.declarations(function) if isinstance(function, ast.Name) else ():
            case [ast.FunctionDef(returns=annotation)]:
                return self._mentions_path(annotation)
            case _:
                return False

    def _is_path_field(self, field: ast.Attribute, seen: frozenset[ast.AST]) -> bool:
        if (name := self_field(field)) is None:
            return False
        owner = enclosing_scope(self._context.parents, field, (ast.ClassDef,))
        declarations = [
            *self._context.binding_inventory.bindings.get(owner, {}).get(name, ()),
            *(
                node
                for node in self._context.nodes(ast.Attribute)
                if isinstance(node.ctx, ast.Store)
                and self_field(node) == name
                and enclosing_scope(self._context.parents, node, (ast.ClassDef,)) is owner
            ),
        ]
        return bool(declarations) and all(
            item in seen or self._declares_path(item, seen | {item}) for item in declarations
        )

    def _mentions_path(self, annotation: ast.expr | None) -> bool:
        parsed = AnnotationSemantics.parse(annotation)
        return parsed is not None and any(
            isinstance(node, ast.Name | ast.Attribute)
            and self._context.annotation_imports.resolves(node, sources=_PATHLIB, symbol="Path")
            for node in walk(parsed)
        )


def _line(node: ast.AST) -> int:
    return node.lineno if isinstance(node, ast.arg | ast.Name) else 0
