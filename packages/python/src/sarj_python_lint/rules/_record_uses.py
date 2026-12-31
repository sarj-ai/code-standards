import ast
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint.rules._ast_index import nodes, own_scope, parent_map
from sarj_python_lint.rules._ast_names import enclosing_scope, unqualified_name


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence

    from sarj_python_lint.rules._production_modules import ProductionModules


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES: Final = (*_FUNCTIONS, ast.Lambda, ast.Module)
_WHOLE_READERS: Final = frozenset(
    {
        *("TypeAdapter", "__dataclass_fields__", "__dict__", "__getattribute__", "asdict", "astuple", "attrgetter"),
        *("get_type_hints", "getmembers", "is_dataclass", "jsonable_encoder", "vars"),
    }
)
_MODULE_READERS: Final = frozenset({("dataclasses", "fields"), ("inspect", "signature")})
_CONTAINER_READS: Final = frozenset({"copy", "get", "items", "pop", "popitem", "popleft", "values"})
_CONTAINER_CALLS: Final = frozenset(
    {"deque", "enumerate", "gather", "iter", "list", "next", "reversed", "tuple", "zip"}
)
_HARMLESS_CALLS: Final = frozenset(
    {"append", "appendleft", "bool", "cast", "extend", "insert", "isinstance", "len", "replace", "type"}
)
_NUMBERED_CALLS: Final = frozenset({"enumerate", "items"})
_PASSING: Final = (
    *(ast.Await, ast.BoolOp, ast.Dict, ast.GeneratorExp, ast.IfExp, ast.List, ast.ListComp, ast.NamedExpr),
    *(ast.Starred, ast.Tuple, ast.keyword),
)
_KEYED_TYPES: Final = frozenset(
    {
        *("AbstractSet", "Counter", "DefaultDict", "Dict", "FrozenSet", "Mapping", "MutableMapping", "MutableSet"),
        *("OrderedDict", "Set", "defaultdict", "dict", "frozenset", "set"),
    }
)
_CLASS_CALLS: Final = frozenset({"cast", "class_row", "isinstance", "issubclass", "map", "partial", "starmap"})
_PLAIN_DECORATORS: Final = frozenset(
    {
        *("abstractmethod", "asynccontextmanager", "cached_property", "classmethod", "contextmanager", "final"),
        *("overload", "override", "property", "staticmethod", "wraps"),
    }
)
_WORD: Final = re.compile(r"\w+")
_MOST_NAMES: Final = 8


class _Position(NamedTuple):
    node: ast.AST
    parent: ast.AST | None


class _LocalCalls(NamedTuple):
    names: frozenset[str]
    takers: frozenset[str]


class _Variable(NamedTuple):
    scope: ast.AST | None
    name: str


def is_read_by_field(owner: ast.ClassDef, modules: ProductionModules) -> bool:
    if (names := _names_that_hold(owner.name, modules)) is None:
        return False
    trees = _trees(names, modules)
    members = frozenset(name for tree in trees for name in _member_names(tree, names))
    if not modules.search(members) or any(modules.naming(name) is None for name in members):
        return False
    readers = list(dict.fromkeys((*trees, *_trees(members, modules))))
    calls = [call for tree in trees for call in nodes(tree, ast.Call) if _builds(call, owner.name)]
    local = _local_calls(readers, names)
    return (
        bool(calls)
        and not any(map(_unpacks_arguments, calls))
        and _reads_a_field(owner, readers)
        and not any(_Values(tree, names, members).are_used_whole(local) for tree in readers)
    )


def _trees(names: frozenset[str], modules: ProductionModules) -> list[ast.Module]:
    return list(dict.fromkeys(tree for name in sorted(names) for tree in modules.naming(name) or ()))


def _member_names(tree: ast.Module, names: frozenset[str]) -> Iterator[str]:
    for function in nodes(tree, *_FUNCTIONS):
        if _returns_a_record(function, names):
            yield function.name
    yield from _Values(tree, names, frozenset()).attributes


def _returns_a_record(function: ast.FunctionDef | ast.AsyncFunctionDef, names: frozenset[str]) -> bool:
    if function.returns is not None:
        return _names_any(function.returns, names)
    return any(
        isinstance(node, ast.Return) and isinstance(node.value, ast.Call) and unqualified_name(node.value.func) in names
        for node in own_scope(function)
    )


def _names_that_hold(name: str, modules: ProductionModules) -> frozenset[str] | None:
    pending = [name]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        trees = modules.naming(current)
        if trees is None or len(seen) > _MOST_NAMES or modules.is_in_a_notebook(current):
            return None
        for tree in trees:
            if (holders := _holders(tree, current)) is None:
                return None
            pending.extend(holders)
    return frozenset(seen)


def _holders(tree: ast.Module, name: str) -> Sequence[str] | None:
    named = [node for node in nodes(tree, ast.Name, ast.Attribute) if unqualified_name(node) == name]
    texts = [node.value for node in nodes(tree, ast.Constant) if isinstance(node.value, str) and name in node.value]
    if any(alias.name == name and alias.asname not in {None, name} for alias in nodes(tree, ast.alias)) or any(
        re.fullmatch(rf"[\w.]+[.:]{re.escape(name)}", text) for text in texts
    ):
        return None
    if not named and not texts and not any(node.name == name for node in nodes(tree, ast.ClassDef)):
        return ()
    if _reads_whole_records(tree):
        return None
    parents = parent_map(tree)
    holders: list[str] = []
    for node in named:
        match _place(node, parents):
            case (
                ast.ClassDef(name=holder)
                | ast.TypeAlias(name=ast.Name(id=holder))
                | ast.Assign(targets=[ast.Name(id=holder)])
            ):
                holders.append(holder)
            case None:
                return None
            case _:
                pass
    return holders


def _reads_whole_records(tree: ast.Module) -> bool:
    imported = {
        (statement.module, alias.name) for statement in nodes(tree, ast.ImportFrom) for alias in statement.names
    }
    return not imported.isdisjoint(_MODULE_READERS) or any(
        map(_is_whole_reader, nodes(tree, ast.Name, ast.Attribute, ast.Call, ast.alias))
    )


def _is_whole_reader(node: ast.Name | ast.Attribute | ast.Call | ast.alias) -> bool:
    match node:
        case ast.Attribute(value=ast.Name(id=module), attr=name) if (module, name) in _MODULE_READERS:
            return True
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name):
            return name in _WHOLE_READERS
        case ast.Call(func=ast.Name(id="getattr"), args=[_, key, *_]):
            return not isinstance(key, ast.Constant)
        case _:
            return False


def _place(node: ast.Name | ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    current: ast.AST = node
    while isinstance(parent := parents.get(current), ast.expr):
        match parent:
            case ast.Attribute():
                return parent
            case ast.Call(func=function):
                return parent if function is current or unqualified_name(function) in _CLASS_CALLS else None
            case ast.Subscript(value=head) if unqualified_name(head) in _KEYED_TYPES and _is_first(node, parent):
                return None
            case _:
                current = parent
    return _statement_place(node, current, parents)


def _statement_place(
    node: ast.Name | ast.Attribute, outermost: ast.AST, parents: Mapping[ast.AST, ast.AST]
) -> ast.AST | None:
    match parent := parents.get(outermost):
        case ast.MatchClass(patterns=positional):
            return None if positional else parent
        case ast.AnnAssign():
            return _field_holder(parent, parents)
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return None if _is_registered(parent) else parent
        case ast.arg():
            function = enclosing_scope(parents, parent, _FUNCTIONS)
            return None if function is not None and _is_registered(function) else parent
        case ast.TypeAlias() | ast.keyword(arg="default_factory"):
            return parent
        case ast.Assign() if isinstance(outermost, ast.BinOp | ast.Subscript):
            return parent
        case _:
            return None if isinstance(node.ctx, ast.Load) else node


def _is_first(node: ast.expr, container: ast.Subscript) -> bool:
    first = container.slice.elts[0] if isinstance(container.slice, ast.Tuple) else container.slice
    return any(part is node for part in nodes(first, ast.Name, ast.Attribute))


def _field_holder(annotation: ast.AnnAssign, parents: Mapping[ast.AST, ast.AST]) -> ast.AST | None:
    match parents.get(annotation):
        case ast.ClassDef(bases=bases, decorator_list=decorators) as holder:
            if is_dataclass(holder):
                return holder
            return None if bases or decorators else annotation
        case _:
            return annotation


def is_dataclass(owner: ast.ClassDef) -> bool:
    return any(_decorator_name(item) == "dataclass" for item in owner.decorator_list)


def _is_registered(function: ast.AST) -> bool:
    return isinstance(function, _FUNCTIONS) and any(
        _decorator_name(item) not in _PLAIN_DECORATORS for item in function.decorator_list
    )


def _decorator_name(decorator: ast.expr) -> str:
    return unqualified_name(decorator.func if isinstance(decorator, ast.Call) else decorator)


def _names_any(annotation: ast.expr, names: frozenset[str]) -> bool:
    return any(unqualified_name(node) in names for node in nodes(annotation, ast.Name, ast.Attribute)) or any(
        isinstance(node.value, str) and not names.isdisjoint(_WORD.findall(node.value))
        for node in nodes(annotation, ast.Constant)
    )


def _builds(call: ast.Call, name: str) -> bool:
    return unqualified_name(call.func) == name or any(unqualified_name(argument) == name for argument in call.args)


def _local_calls(readers: Iterable[ast.Module], names: frozenset[str]) -> _LocalCalls:
    functions = [function for tree in readers for function in nodes(tree, *_FUNCTIONS)]
    classes = frozenset(owner.name for tree in readers for owner in nodes(tree, ast.ClassDef))
    takers = (
        function.name
        for function in functions
        if any(
            argument.annotation is not None and _names_any(argument.annotation, names)
            for argument in nodes(function.args, ast.arg)
        )
    )
    return _LocalCalls(classes.union(function.name for function in functions), classes.union(takers))


def _unpacks_arguments(call: ast.Call) -> bool:
    return any(isinstance(argument, ast.Starred) for argument in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    )


def _reads_a_field(owner: ast.ClassDef, trees: Iterable[ast.Module]) -> bool:
    fields = _field_names(owner)
    names = frozenset({owner.name})
    return any(
        _loads(node, fields) or _checks_class(node, names)
        for tree in trees
        for node in nodes(tree, ast.Attribute, ast.Call, ast.MatchClass)
    )


def _field_names(owner: ast.ClassDef) -> frozenset[str]:
    return frozenset(
        unqualified_name(statement.target) for statement in owner.body if isinstance(statement, ast.AnnAssign)
    )


def _loads(node: ast.AST, fields: frozenset[str]) -> bool:
    return isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in fields


def _checks_class(node: ast.AST, names: frozenset[str]) -> bool:
    match node:
        case ast.MatchClass(cls=checked) | ast.Call(func=ast.Name(id="isinstance"), args=[_, checked]):
            return _names_any(checked, names)
        case _:
            return False


@final
class _Values:
    def __init__(self, tree: ast.Module, names: frozenset[str], members: frozenset[str]) -> None:
        self._tree = tree
        self._parents = parent_map(tree)
        self._names = names
        self._members = members
        self.attributes: set[str] = set()
        self._variables: set[_Variable] = set()
        size = -1
        while size < (size := len(self.attributes) + len(self._variables)):
            for targets in (self._declared(), self._assigned(), self._looped()):
                for target in targets:
                    self._bind(target)

    def are_used_whole(self, local: _LocalCalls) -> bool:
        return any(
            self._is_record(node) and self._is_used_whole(node, local)
            for node in nodes(self._tree, ast.Name, ast.Attribute, ast.Call)
        )

    def _declared(self) -> Iterator[ast.expr | ast.arg]:
        for node in nodes(self._tree, ast.arg, ast.AnnAssign, ast.Call):
            match node:
                case ast.arg(annotation=ast.expr() as annotation) if _names_any(annotation, self._names):
                    yield node
                case ast.AnnAssign(target=target, annotation=annotation) if _names_any(annotation, self._names):
                    yield target
                case ast.Call(args=[checked, *_]) if _checks_class(node, self._names):
                    yield checked
                case _:
                    pass

    def _assigned(self) -> Iterator[ast.expr]:
        for node in nodes(self._tree, ast.Assign, ast.NamedExpr, ast.withitem):
            match node:
                case ast.Assign(targets=targets, value=value):
                    pass
                case ast.NamedExpr(target=target, value=value):
                    targets = [target]
                case ast.withitem(context_expr=value, optional_vars=ast.expr() as target):
                    targets = [target]
                case _:
                    continue
            if self._carries(value):
                yield from targets

    def _looped(self) -> Iterator[ast.expr]:
        for loop in nodes(self._tree, ast.For, ast.AsyncFor, ast.comprehension):
            if self._carries(loop.iter):
                match loop.target, loop.iter:
                    case ast.Tuple(elts=[_, value]), ast.Call(func=function) if (
                        unqualified_name(function) in _NUMBERED_CALLS
                    ):
                        yield value
                    case _:
                        yield loop.target

    def _bind(self, target: ast.expr | ast.arg) -> None:
        match target:
            case ast.Name(id=name) if isinstance(self._parents.get(self._parents.get(target, target)), ast.ClassDef):
                self.attributes.add(name)
            case ast.arg(arg=name) | ast.Name(id=name):
                self._variables.add(_Variable(self._scope(target), name))
            case ast.Attribute(attr=name):
                self.attributes.add(name)
            case ast.Tuple(elts=parts) | ast.List(elts=parts):
                for part in parts:
                    self._bind(part)
            case ast.Starred(value=part) | ast.Subscript(value=part):
                self._bind(part)
            case _:
                pass

    def _carries(self, value: ast.expr) -> bool:
        return any(
            self._is_record(node) and self._destination(node, value).node is value
            for node in nodes(value, ast.Name, ast.Attribute, ast.Call)
        )

    def _destination(self, value: ast.expr, stop: ast.AST | None = None) -> _Position:
        node: ast.AST = value
        parent = self._parents.get(node)
        while node is not stop and parent is not None and self._passes_on(node, parent):
            node, parent = parent, self._parents.get(parent)
        return _Position(node, parent)

    def _passes_on(self, node: ast.AST, parent: ast.AST) -> bool:
        match parent:
            case ast.Dict(keys=keys):
                return node not in keys
            case ast.DictComp(value=value) | ast.Subscript(value=value):
                return value is node
            case ast.Attribute(attr=name):
                return name in _CONTAINER_READS
            case ast.Call(func=function):
                name = unqualified_name(function)
                return name in (_CONTAINER_READS if function is node else _CONTAINER_CALLS)
            case ast.BinOp(op=operator):
                return isinstance(operator, ast.Add | ast.BitOr)
            case _:
                return isinstance(parent, _PASSING)

    def _scope(self, node: ast.AST) -> ast.AST | None:
        return enclosing_scope(self._parents, node, _SCOPES)

    def _is_record(self, node: ast.expr) -> bool:
        match node:
            case ast.Attribute(attr=name):
                return name in self.attributes or name in self._members
            case ast.Name(id="self"):
                owner = enclosing_scope(self._parents, node, (ast.ClassDef,))
                return isinstance(owner, ast.ClassDef) and owner.name in self._names
            case ast.Name(id=name):
                scope = self._scope(node)
                while scope is not None and _Variable(scope, name) not in self._variables:
                    scope = self._scope(scope)
                return scope is not None
            case ast.Call(func=function):
                return unqualified_name(function) in self._names | self._members
            case _:
                return False

    def _is_used_whole(self, value: ast.expr, local: _LocalCalls) -> bool:
        node, parent = self._destination(value)
        match parent:
            case ast.Compare(left=left, ops=[operator, *_], comparators=[right, *_]):
                return not isinstance(right, ast.Constant) and (
                    isinstance(operator, ast.Eq | ast.NotEq)
                    or (
                        isinstance(operator, ast.In | ast.NotIn)
                        and (left is node or isinstance(node, ast.List | ast.Tuple))
                    )
                )
            case ast.Subscript(slice=index):
                return index is node
            case ast.Dict(keys=keys):
                return node in keys
            case ast.DictComp(key=key):
                return key is node
            case ast.Call(func=function):
                return function is not node and not self._is_local(function, local)
            case _:
                return isinstance(parent, ast.BinOp | ast.FormattedValue | ast.MatchValue | ast.Set | ast.SetComp)

    def _is_local(self, function: ast.expr, local: _LocalCalls) -> bool:
        name = unqualified_name(function)
        match function:
            case _ if name in _HARMLESS_CALLS:
                return True
            case ast.Name() | ast.Attribute(value=ast.Name(id="self" | "cls")):
                return name in local.names
            case _:
                caller = enclosing_scope(self._parents, function, _FUNCTIONS)
                is_wrapper_of_same_name = isinstance(caller, _FUNCTIONS) and caller.name == name
                return name in local.takers and not is_wrapper_of_same_name
