import ast
import builtins
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
import sys

from sarj_python_lint.rules._ast_names import expression_root, terminal_name


LIBRARY = ""
MOCK = "Mock"
_MOCKS = frozenset({"AsyncMock", "MagicMock", "Mock", "create_autospec"})
_UNTYPED = frozenset({"Any", "object"})
_NOTHING: frozenset[str] = frozenset()


@dataclass(eq=False, slots=True)
class StoreClass:
    name: str
    bases: tuple[str, ...]
    opaque: bool
    decorators: Mapping[str, list[ast.expr]]
    attributes: defaultdict[str, list[_Binding]] = field(default_factory=lambda: defaultdict(list))
    parents: list[StoreClass] = field(default_factory=list)


def lineage(owner: StoreClass) -> set[StoreClass]:
    found: set[StoreClass] = set()
    pending = [owner]
    while pending:
        each = pending.pop()
        if each not in found:
            found.add(each)
            pending.extend(each.parents)
    return found


class Modules:
    def __init__(self, sources: Mapping[Path, str]) -> None:
        self._sources = sources
        self._files: defaultdict[str, set[Path]] = defaultdict(set)
        self._packages: set[str] = set()
        for path in sources:
            parts = path.with_suffix("").parts
            parts = parts[:-1] if parts[-1] == "__init__" else parts
            for start in range(len(parts)):
                self._files[".".join(parts[start:])].add(path)
                self._packages.update(".".join(parts[start:end]) for end in range(start + 1, len(parts)))

    def has(self, module: str, importer: Path) -> bool:
        return module in self._packages or bool(self._files.get(module, set[Path]()) - {importer})

    def defines(self, module: str, name: str, importer: Path) -> bool:
        if name == "*" or self.has(f"{module}.{name}", importer):
            return self.has(module, importer)
        return any(name in self._sources[path] for path in self._files.get(module, ()) if path != importer)


class Imports:
    def __init__(self, path: Path, tree: ast.Module, modules: Modules) -> None:
        self.aliases: dict[str, str] = {}
        self.library: set[str] = set()
        self.standard: set[str] = set()
        self.modules: set[str] = set()
        self.has_library_star = False
        for node in ast.walk(tree):
            match node:
                case ast.Import(names=names):
                    self._import_modules(names, path, modules)
                case ast.ImportFrom():
                    self._import_names(node, path, modules)
                case _:
                    pass

    def _import_modules(self, names: Iterable[ast.alias], path: Path, modules: Modules) -> None:
        for alias in names:
            bound = alias.asname or alias.name.split(".", maxsplit=1)[0]
            self.modules.add(bound)
            self._add(bound, bound, None if modules.has(alias.name, path) else alias.name)

    def _import_names(self, node: ast.ImportFrom, path: Path, modules: Modules) -> None:
        for alias in node.names:
            bound = alias.asname or alias.name
            known = node.level > 0 or node.module is None or modules.defines(node.module, alias.name, path)
            self._add(bound, alias.name, None if known else node.module)
            self.has_library_star |= bound == "*" and not known
            if known and modules.has(f"{node.module}.{alias.name}" if node.module else alias.name, path):
                self.modules.add(bound)

    def _add(self, bound: str, original: str, library: str | None) -> None:
        self.aliases[bound] = original
        if library is not None:
            self.library.add(bound)
            if library.split(".", maxsplit=1)[0] in sys.stdlib_module_names:
                self.standard.add(bound)

    def original(self, name: str) -> str:
        return self.aliases.get(name, name)

    def is_standard(self, name: str | None) -> bool:
        return name in self.standard or (name in dir(builtins) and name not in self.aliases)


@dataclass(eq=False, slots=True)
class Scope:
    imports: Imports
    owner: StoreClass | None = None
    parent: Scope | None = None
    names: defaultdict[str, list[_Binding]] = field(default_factory=lambda: defaultdict(list))

    def bound(self, name: str) -> list[_Binding]:
        scope: Scope | None = self
        while scope is not None:
            if (bindings := scope.names.get(name)) is not None:
                return bindings
            scope = scope.parent
        return []


@dataclass(frozen=True, eq=False, slots=True)
class _Binding:
    name: str
    node: ast.expr | None
    scope: Scope
    is_annotation: bool = False


class Bindings:
    def __init__(self) -> None:
        self.by_name: defaultdict[str, list[_Binding]] = defaultdict(list)

    def enter_function(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda, outer: Scope, class_body: StoreClass | None
    ) -> Scope:
        scope = Scope(outer.imports, class_body or outer.owner, outer)
        if not isinstance(function, ast.Lambda):
            self._bind_function(function, scope, outer.names if class_body is None else class_body.attributes)
        arguments = function.args
        positional = [*arguments.posonlyargs, *arguments.args]
        defaults = [*[None] * (len(positional) - len(arguments.defaults)), *arguments.defaults, *arguments.kw_defaults]
        for argument, default in zip([*positional, *arguments.kwonlyargs], defaults, strict=True):
            if argument.arg not in {"self", "cls"}:
                self._add_parameter(scope, argument, default)
        for argument in filter(None, (arguments.vararg, arguments.kwarg)):
            self._add_parameter(scope, argument, None)
        return scope

    def _bind_function(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, scope: Scope, names: defaultdict[str, list[_Binding]]
    ) -> None:
        if function.returns is not None:
            self._add(names, _Binding(function.name, function.returns, scope, is_annotation=True))
            return
        self._add(names, _Binding(function.name, None, scope))
        for node in ast.walk(function):
            if isinstance(node, ast.Return | ast.Yield) and node.value is not None:
                self._add(names, _Binding(function.name, node.value, scope))

    def _add_parameter(self, scope: Scope, argument: ast.arg, default: ast.expr | None) -> None:
        annotated = argument.annotation is not None
        node = argument.annotation if annotated else default
        if isinstance(node, ast.Constant) and not annotated:
            node = None
        self._add(scope.names, _Binding(argument.arg, node, scope, annotated))

    def add_import(self, name: str, scope: Scope) -> None:
        self.by_name[name].append(_Binding(name, ast.Name(name, ast.Load()), Scope(scope.imports)))

    def collect(self, node: ast.AST, scope: Scope, class_body: StoreClass | None) -> None:
        names = scope.names if class_body is None else class_body.attributes
        match node:
            case ast.AnnAssign(target=target, annotation=annotation):
                self._bind(target, annotation, scope, names, is_annotation=True)
            case ast.MatchAs(name=str() as name) | ast.MatchStar(name=str() as name):
                self._add(names, _Binding(name, ast.Name("object", ast.Load()), scope, is_annotation=True))
            case ast.Assign(targets=targets, value=value):
                for target in targets:
                    self._bind(target, value, scope, names)
            case (
                ast.NamedExpr(target=target, value=value)
                | ast.For(target=target, iter=value)
                | ast.AsyncFor(target=target, iter=value)
                | ast.comprehension(target=target, iter=value)
                | ast.withitem(context_expr=value, optional_vars=ast.expr() as target)
            ):
                self._bind(target, value, scope, names)
            case _:
                pass

    def _bind(
        self,
        target: ast.expr,
        node: ast.expr,
        scope: Scope,
        names: defaultdict[str, list[_Binding]],
        *,
        is_annotation: bool = False,
    ) -> None:
        match target:
            case ast.Tuple(elts=targets) | ast.List(elts=targets):
                values = node.elts if isinstance(node, ast.Tuple | ast.List) else []
                paired = values if len(values) == len(targets) else [node] * len(targets)
                for each, value in zip(targets, paired, strict=True):
                    self._bind(each, value, scope, names)
            case ast.Starred(value=inner):
                self._bind(inner, node, scope, names)
            case ast.Name(id=name):
                self._add(names, _Binding(name, node, scope, is_annotation))
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name) if scope.owner is not None:
                self._add(scope.owner.attributes, _Binding(name, node, scope, is_annotation))
            case ast.Attribute(attr=name):
                self.by_name[name].append(_Binding(name, node, scope, is_annotation))
            case _:
                pass

    def _add(self, names: defaultdict[str, list[_Binding]], binding: _Binding) -> None:
        names[binding.name].append(binding)
        self.by_name[binding.name].append(binding)


class ReceiverTypes:
    def __init__(self, classes: Iterable[StoreClass], bindings: Bindings) -> None:
        self._classes: defaultdict[str, list[StoreClass]] = defaultdict(list)
        for owner in classes:
            self._classes[owner.name].append(owner)
        self._bindings = bindings
        self._active: set[_Binding] = set()
        self._guesses: dict[str, frozenset[str]] = {}
        self._guessing = False

    def is_one_of(self, owners: frozenset[str], value: ast.expr, scope: Scope) -> bool:
        types = self._of(value, scope)
        foreign = (name == LIBRARY or self._is_opaque(name) for name in types - owners - {MOCK})
        return not types.isdisjoint(owners | {MOCK}) and not any(foreign)

    def _is_opaque(self, name: str) -> bool:
        return any(each.opaque for owner in self._classes.get(name, ()) for each in lineage(owner))

    def _of(self, value: ast.expr, scope: Scope) -> frozenset[str]:
        match value:
            case ast.Name(id="self" | "cls"):
                return _NOTHING if scope.owner is None else frozenset({scope.owner.name})
            case ast.Name(id=name):
                return self._of_name(name, scope)
            case ast.Attribute(value=inner, attr=name):
                return self._of_attribute(inner, name, scope)
            case ast.Call():
                return self._of_call(value, scope)
            case ast.Await(value=inner) | ast.Subscript(value=inner) | ast.Starred(value=inner):
                return self._of(inner, scope)
            case ast.NamedExpr(value=inner) | ast.ListComp(elt=inner) | ast.GeneratorExp(elt=inner):
                return self._of(inner, scope)
            case ast.BoolOp(values=values) | ast.Tuple(elts=values) | ast.List(elts=values) | ast.Dict(values=values):
                return self._of_each(values, scope)
            case ast.IfExp(body=body, orelse=orelse):
                return self._of_each((body, orelse), scope)
            case _:
                return _NOTHING

    def _of_each(self, values: Iterable[ast.expr], scope: Scope) -> frozenset[str]:
        return _NOTHING.union(*(self._of(value, scope) for value in values))

    def _of_name(self, name: str, scope: Scope) -> frozenset[str]:
        original = scope.imports.original(name)
        if bound := scope.bound(name):
            return self._of_bindings(bound)
        if name in scope.imports.library:
            return frozenset({MOCK if original in _MOCKS else LIBRARY})
        if name in scope.imports.modules:
            return _NOTHING
        if original in self._classes:
            return frozenset({original})
        return frozenset({LIBRARY}) if scope.imports.has_library_star else self._guess(original)

    def _of_attribute(self, inner: ast.expr, name: str, scope: Scope) -> frozenset[str]:
        if name in _MOCKS and expression_root(inner) in scope.imports.standard:
            return frozenset({MOCK})
        holders = self._of(inner, scope)
        if not holders:
            return frozenset({name}) if name in self._classes else self._guess(name)
        return _NOTHING.union(*(self._of_member(holder, name) for holder in holders))

    def _of_member(self, holder: str, name: str) -> frozenset[str]:
        if holder in {LIBRARY, MOCK}:
            return frozenset({holder})
        members = [
            binding
            for owner in self._classes[holder]
            for each in lineage(owner)
            for binding in each.attributes.get(name, ())
        ]
        if not members and self._is_opaque(holder):
            return frozenset({LIBRARY})
        return self._of_bindings(members)

    def _of_call(self, call: ast.Call, scope: Scope) -> frozenset[str]:
        name = terminal_name(call.func) or ""
        root = expression_root(call.func)
        if name == "cast" and scope.imports.is_standard(root) and call.args:
            return self._of_annotation(call.args[0], scope)
        if isinstance(call.func, ast.Name) and scope.imports.is_standard(name) and name not in scope.imports.standard:
            return self._of_each(call.args, scope)
        types = self._of(call.func, scope)
        specs = [*call.args[:1], *(each.value for each in call.keywords if each.arg in {"spec", "spec_set"})]
        return self._of(specs[0], scope) if types == {MOCK} and specs else types

    def _of_bindings(self, bindings: Iterable[_Binding]) -> frozenset[str]:
        return _NOTHING.union(*map(self._of_binding, bindings))

    def _of_binding(self, binding: _Binding) -> frozenset[str]:
        if binding.node is None:
            return self._guess(binding.name)
        if binding in self._active:
            return _NOTHING
        self._active.add(binding)
        try:
            resolve = self._of_annotation if binding.is_annotation else self._of
            return resolve(binding.node, binding.scope)
        finally:
            self._active.remove(binding)

    def _guess(self, name: str) -> frozenset[str]:
        if (known := self._guesses.get(name)) is not None:
            return known
        if self._guessing:
            return _NOTHING
        self._guessing = True
        try:
            types = self._of_bindings(self._bindings.by_name.get(name, ()))
        finally:
            self._guessing = False
        self._guesses[name] = types
        return types

    def _of_annotation(self, node: ast.expr, scope: Scope) -> frozenset[str]:
        match node:
            case ast.Name() | ast.Attribute():
                return self._of_annotated_name(terminal_name(node) or "", expression_root(node) or "", scope)
            case ast.Constant(value=str() as text):
                try:
                    return self._of_annotation(ast.parse(text, mode="eval").body, scope)
                except SyntaxError:
                    return frozenset({LIBRARY})
            case _:
                children = (child for child in ast.iter_child_nodes(node) if isinstance(child, ast.expr))
                return _NOTHING.union(*(self._of_annotation(child, scope) for child in children))

    def _of_annotated_name(self, name: str, root: str, scope: Scope) -> frozenset[str]:
        original = scope.imports.original(name) if name == root else name
        if original in _MOCKS:
            return frozenset({MOCK})
        if scope.imports.is_standard(root) and original not in _UNTYPED:
            return _NOTHING
        return frozenset({original if root not in scope.imports.library and original in self._classes else LIBRARY})
