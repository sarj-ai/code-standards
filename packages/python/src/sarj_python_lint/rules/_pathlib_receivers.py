import ast
from collections import defaultdict
from functools import cached_property
from typing import TYPE_CHECKING, final

from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import enclosing_scope, is_none, self_field


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._runtime_names import RuntimeNames


_CONSTRUCTORS = frozenset({"pathlib.Path", "pathlib.Path.cwd", "pathlib.Path.home", "importlib.resources.files"})
_RUFF_REPORTED = frozenset({"absolute", "expanduser", "glob", "iterdir", "resolve", "rglob"})
_PATH_METHODS = _RUFF_REPORTED | {"joinpath", "with_name", "with_suffix"}


@final
class PathReceivers:
    def __init__(self, context: PythonFileContext, names: RuntimeNames) -> None:
        self._context = context
        self._names = names

    def path_sources(self, expression: ast.expr) -> set[ast.AST] | None:
        pending: list[ast.AST] = [expression]
        seen: set[ast.AST] = set()
        while pending:
            if (node := pending.pop()) in seen:
                continue
            seen.add(node)
            if (sources := self._sources(node)) is None:
                return None
            pending.extend(sources)
        return seen

    def ruff_reports(self, method: ast.expr) -> bool:
        if not isinstance(method, ast.Attribute):
            return False
        return self._ruff_infers(method.value, annotated=method.attr != "open") or any(
            isinstance(node, ast.Attribute)
            and node.attr in _RUFF_REPORTED
            and node.lineno == method.lineno
            and self._ruff_infers(node.value, annotated=True)
            for source in self.path_sources(method.value) or ()
            for node in walk(source)
        )

    def _ruff_infers(self, receiver: ast.expr, *, annotated: bool) -> bool:
        if not isinstance(receiver, ast.Name):
            return self._constructs_path(receiver)
        declarations = [item for item in self._names.declarations(receiver) if _line(item) <= receiver.lineno]
        match [self._context.parents.get(item) if isinstance(item, ast.Name) else item for item in declarations]:
            case [ast.arg(annotation=annotation) | ast.AnnAssign(annotation=annotation)]:
                return annotated and not isinstance(annotation, ast.Constant)
            case [ast.Assign(value=value) | ast.NamedExpr(value=value)]:
                return self._constructs_path(value)
            case _:
                return False

    def _constructs_path(self, value: ast.expr) -> bool:
        return isinstance(value, ast.Call) and self._names.imported_qualified(value.func) == "pathlib.Path"

    def _sources(self, node: ast.AST) -> Sequence[ast.AST] | None:
        match node:
            case ast.Name(ctx=ast.Load()):
                return self._names.declarations(node) or None
            case ast.Attribute(value=value, attr=name, ctx=ast.Load()) if name in {"parent", "parents"}:
                return (value,)
            case ast.Attribute(ctx=ast.Load()):
                return self._fields.get((self._class(node), self_field(node)))
            case ast.arg(annotation=annotation):
                return self._annotated(annotation)
            case ast.Name() | ast.Attribute():
                return self._declared(node)
            case (
                ast.BinOp(left=value)
                | ast.Subscript(value=value)
                | ast.NamedExpr(value=value)
                | ast.Call(func=ast.Name(id="sorted"), args=[value, *_])
                | ast.ListComp(elt=value)
                | ast.GeneratorExp(elt=value)
            ):
                return (value,)
            case ast.BoolOp(values=values):
                return values
            case ast.Call(func=function):
                return self._called(function)
            case _:
                return None

    def _declared(self, target: ast.AST) -> Sequence[ast.AST] | None:
        match self._context.parents.get(target):
            case ast.AnnAssign(annotation=annotation):
                return self._annotated(annotation)
            case (
                ast.Assign(value=value)
                | ast.NamedExpr(value=value)
                | ast.For(iter=value)
                | ast.comprehension(iter=value)
            ):
                return (value,)
            case _:
                return None

    def _called(self, function: ast.expr) -> Sequence[ast.AST] | None:
        if self._names.imported_qualified(function) in _CONSTRUCTORS:
            return ()
        if isinstance(function, ast.Attribute):
            return (function.value,) if function.attr in _PATH_METHODS else None
        match self._names.declarations(function) if isinstance(function, ast.Name) else ():
            case [ast.FunctionDef(returns=annotation)]:
                return self._annotated(annotation)
            case _:
                return None

    def _annotated(self, annotation: ast.expr | None) -> Sequence[ast.AST] | None:
        imports = self._context.annotation_imports
        members = [
            imports.resolves(member, sources=frozenset({"pathlib"}), symbol="Path")
            for member in self._context.annotation_semantics.transparent_members(annotation)
            if not is_none(member)
        ]
        return () if members and all(members) else None

    @cached_property
    def _fields(self) -> Mapping[tuple[ast.AST | None, str | None], Sequence[ast.AST]]:
        fields: dict[tuple[ast.AST | None, str | None], list[ast.AST]] = defaultdict(list)
        for owner in self._context.nodes(ast.ClassDef):
            for name, declarations in self._context.binding_inventory.bindings.get(owner, {}).items():
                fields[owner, name].extend(declarations)
        for node in self._context.nodes(ast.Attribute):
            if isinstance(node.ctx, ast.Store) and (name := self_field(node)) is not None:
                fields[self._class(node), name].append(node)
        return fields

    def _class(self, node: ast.AST) -> ast.AST | None:
        return enclosing_scope(self._context.parents, node, (ast.ClassDef,))


def _line(node: ast.AST) -> int:
    return node.lineno if isinstance(node, ast.arg | ast.Name) else 0
