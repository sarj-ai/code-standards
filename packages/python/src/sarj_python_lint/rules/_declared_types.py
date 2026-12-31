import ast
import builtins
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint._repository_words import is_only_module, module_file
from sarj_python_lint.rules._ast_names import unqualified_name
from sarj_python_lint.rules._inline_proofs import replaces_attribute


if TYPE_CHECKING:
    from collections.abc import Iterable


_MAX_DEPTH: Final = 12
_MAX_HOPS: Final = 4
_PAIR: Final = 2
_NOTHING: Final = "None"
_UNION: Final = "|"
_LITERAL: Final = "Literal"
_REST: Final = "..."
_UNREAD: Final = "?"
_REPEATED: Final = "?~"
_PROXY: Final = "MappingProxyType"
_TYPE_WORDS: Final = re.compile(r"[\w\s.,\[\]|]+")
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_FUNCTION_SCOPES: Final = (
    *_FUNCTIONS,
    ast.Lambda,
    ast.ListComp,
    ast.SetComp,
    ast.DictComp,
    ast.GeneratorExp,
)
_SCALARS: Final = frozenset({"bool", "bytes", "complex", "float", "int", "range", "str"})
_BUILTIN_COLLECTIONS: Final = frozenset({"dict", "frozenset", "list", "set", "tuple"})
_ABSTRACT: Final = frozenset(
    {
        "AbstractSet",
        "Collection",
        "Iterable",
        "Iterator",
        "Mapping",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "Sequence",
        "Set",
    }
)
_COLLECTIONS: Final = frozenset({"OrderedDict", "defaultdict", "deque"})
MAPPINGS: Final = frozenset({"MappingProxyType", "Mapping", "MutableMapping", "OrderedDict", "defaultdict", "dict"})
_INDEXED: Final = frozenset({"MutableSequence", "Sequence", "deque", "list"})
_ITERATED: Final = MAPPINGS | (_ABSTRACT - {"Mapping", "MutableMapping"}) | {"deque", "frozenset", "list", "set"}
_WRAPPERS: Final = frozenset({"Annotated", "ClassVar", "Final"})
_TYPING_WORDS: Final = _WRAPPERS | {"Literal", "NewType", "Optional", "Union"}
_HEADS_BY_MODULE: Final[Mapping[str, frozenset[str]]] = {
    "collections": _COLLECTIONS,
    "collections.abc": _ABSTRACT,
    "types": frozenset({"MappingProxyType"}),
    "typing": _ABSTRACT | _TYPING_WORDS,
    "typing_extensions": _ABSTRACT | _TYPING_WORDS,
}
_PLAIN_CLASSES: Final[Mapping[str, frozenset[str]]] = {
    "datetime": frozenset({"date", "datetime", "time", "timedelta"}),
    "decimal": frozenset({"Decimal"}),
    "fractions": frozenset({"Fraction"}),
    "pathlib": frozenset({"Path", "PurePath", "PurePosixPath"}),
    "uuid": frozenset({"UUID"}),
}
_TEXT_TO_TEXT: Final = frozenset(
    {
        "capitalize",
        "casefold",
        "format",
        "join",
        "lower",
        "lstrip",
        "removeprefix",
        "removesuffix",
        "replace",
        "rstrip",
        "strip",
        "title",
        "translate",
        "upper",
        "zfill",
    }
)
_TEXT_TO_LIST: Final = frozenset({"rsplit", "split", "splitlines"})
_KEEPING_DECORATORS: Final = frozenset(
    {
        "dataclasses.dataclass",
        "enum.unique",
        "enum.verify",
        "functools.total_ordering",
        "pydantic.dataclasses.dataclass",
        "typing.final",
        "typing_extensions.final",
    }
)
_PLAIN_BASES: Final = frozenset(
    {
        "abc.ABC",
        "pydantic.BaseModel",
        "pydantic_settings.BaseSettings",
        "typing.NamedTuple",
        "typing.Protocol",
        "typing.TypedDict",
        "typing_extensions.TypedDict",
    }
)
_FINAL: Final = frozenset({"typing.final", "typing_extensions.final"})
_TRUTHFUL: Final = _FINAL | {"abc.abstractmethod", "typing.override", "typing_extensions.override"}
_PLAIN_LOOKUPS: Final = frozenset({"abstractmethod", "classmethod", "final", "override", "staticmethod"})
_PATHS: Final = frozenset({"pathlib.Path", "pathlib.PurePath", "pathlib.PurePosixPath"})
_PATH_TO_PATH: Final = frozenset(
    {"absolute", "expanduser", "joinpath", "relative_to", "resolve", "with_name", "with_stem", "with_suffix"}
)
_NONE_MEMBERS: Final = frozenset(dir(None))
_PROTOCOLS: Final = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_SELF: Final = frozenset({"Self"})
_PROPERTIES: Final = frozenset({"cached_property", "property"})


@dataclass(frozen=True, slots=True)
class KnownType:
    head: str
    args: tuple[KnownType, ...] = ()

    @property
    def is_never_none(self) -> bool:
        match self.head:
            case "|":
                return all(member.is_never_none for member in self.args)
            case _:
                return self.head != _NOTHING and not self.is_unread

    @property
    def is_unread(self) -> bool:
        return self.head.startswith(_UNREAD)

    @property
    def is_repeated_alias(self) -> bool:
        return self.head.startswith(_REPEATED)

    @property
    def without_none(self) -> KnownType:
        return _union(member for member in self.members if member.head != _NOTHING)

    @property
    def members(self) -> tuple[KnownType, ...]:
        return self.args if self.head == _UNION else (self,)

    @property
    def item(self) -> KnownType | None:
        match self:
            case KnownType(head="tuple", args=[only, KnownType(head="...")]):
                return only
            case KnownType(head="tuple", args=[first, *others]) if all(other == first for other in others):
                return first
            case KnownType(head="str"):
                return self
            case KnownType(head="range"):
                return _INT
            case KnownType(head=head, args=[first, *_]) if head in _ITERATED:
                return first
            case _:
                return None


class ClassSite(NamedTuple):
    context: PythonFileContext
    node: ast.ClassDef


class Alias(NamedTuple):
    context: PythonFileContext
    value: ast.expr


class _ImportSource(NamedTuple):
    module: str
    name: str


class _Name(NamedTuple):
    context: PythonFileContext
    nodes: Sequence[ast.AST]


_STR: Final = KnownType("str")
_INT: Final = KnownType("int")


def _union(members: Iterable[KnownType]) -> KnownType:
    flat = {part for member in members for part in member.members}
    return flat.pop() if len(flat) == 1 else KnownType(_UNION, tuple(sorted(flat, key=repr)))


@final
class DeclaredTypes:
    def __init__(self, context: PythonFileContext, *, refuses_rebinding: bool = False) -> None:
        self._context = context
        self._refuses_rebinding = refuses_rebinding
        self._classes: dict[str, ClassSite] = {}
        self._new_types: dict[str, KnownType] = {}
        self._active: set[ast.AST] = set()
        self._files: dict[str, Path | None] = {}
        self._modules: dict[Path, PythonFileContext] = {}
        self._certain: dict[tuple[Path, str, Path], bool] = {}
        self._read: set[Path] = set()

    def of(self, node: ast.expr) -> KnownType | None:
        context = self._context
        if context.rebinds_names:
            return None
        return self._value(node, context)

    def start_reading(self) -> None:
        self._read.clear()

    @property
    def files_read(self) -> tuple[PythonFileContext, ...]:
        others = (self._modules[path] for path in sorted(self._read) if path != self._context.path.absolute())
        return self._context, *others

    def class_of(self, known: KnownType) -> ClassSite | None:
        return self._classes.get(known.head)

    def annotated(self, annotation: ast.expr, context: PythonFileContext) -> KnownType | None:
        return self._annotation(annotation, context)

    def base_of(self, known: KnownType) -> KnownType | None:
        return self._new_types.get(known.head)

    def alias_value(self, node: ast.Name, context: PythonFileContext) -> Alias | None:
        match self._settled_name(node.id, node, context):
            case _Name(context=owner, nodes=[ast.Name() as target]):
                pass
            case _:
                return None
        match owner.parents.get(target):
            case ast.Assign(targets=[_], value=value) | ast.AnnAssign(value=ast.expr() as value):
                return Alias(owner, value)
            case _:
                return None

    def bare_class(self, node: ast.expr, context: PythonFileContext) -> ClassSite | None:
        site = self._class_named(node, context) if isinstance(node, ast.Name) else None
        return None if site is None or site.node.type_params else site

    def is_bare_scalar(self, node: ast.expr, context: PythonFileContext) -> bool:
        if not isinstance(node, ast.Name) or (found := self._settled_name(node.id, node, context)) is None:
            return False
        match found.nodes:
            case []:
                return node.id in {"float", "int", "str"}
            case [ast.alias()]:
                return self.origin(node, context) == "uuid.UUID"
            case [ast.Name() as target]:
                pass
            case _:
                return False
        match found.context.parents.get(target):
            case ast.Assign(targets=[_], value=ast.Call(func=ast.Name() as callee, args=[_, base])):
                return self._head(callee.id, callee, found.context) == "NewType" and self.is_bare_scalar(
                    base, found.context
                )
            case _:
                return False

    def may_be_reassigned(self, node: ast.Attribute) -> bool:
        if not isinstance(node.value, ast.Name):
            return True
        if (site := self._class_named(node.value, self._context)) is not None:
            return self._class_member_may_change(site, node.attr)
        match self._found(node.value.id, node, self._context):
            case _Name(nodes=[ast.alias() as alias]):
                pass
            case _:
                return True
        if not isinstance(self._context.parents.get(alias), ast.Import):
            return self._imported(alias, self._context) is not None
        if alias.asname is None and "." in alias.name:
            return True
        module = self._module_file(alias.name)
        return module is not None and (
            module.tree is None
            or module.rebinds_names
            or not _is_settled_member(module.tree, node.attr, module, absent=False)
        )

    def _class_member_may_change(self, site: ClassSite, name: str) -> bool:
        for _ in range(_MAX_HOPS):
            if (
                not _is_settled_member(site.node, name, site.context, absent=True)
                or site.node.keywords
                or not all(self._keeps_the_class(item, site.context) for item in site.node.decorator_list)
                or not all(self._is_class_name(base, site.context) for base in site.node.bases)
            ):
                return True
            known = self._known_bases(site)
            if not known or name in site.context.binding_inventory.bindings.get(site.node, {}):
                return False
            if len(known) > 1:
                return True
            site = known[0]
        return True

    def _is_class_name(self, base: ast.expr, context: PythonFileContext) -> bool:
        if not isinstance(base, ast.Name) or (found := self._settled_name(base.id, base, context)) is None:
            return False
        return not found.nodes or isinstance(found.nodes[0], ast.ClassDef | ast.alias)

    def _known_bases(self, site: ClassSite) -> Sequence[ClassSite]:
        above = (self._class_named(base, site.context) for base in site.node.bases if isinstance(base, ast.Name))
        return [base for base in above if base is not None]

    def _module_file(self, module: str) -> PythonFileContext | None:
        context = self._context
        session = context.session
        path = session.local_source.resolve_module(context.path, module, 0, facts=session.first_party)
        if path is None and session.project is None and session.source_inputs is None:
            path = self._elsewhere(module, context.path)
        source = None if path is None else session.local_source.read_module(path)
        return None if source is None else self._module(source.path, source.source)

    def named(self, name: str) -> KnownType | None:
        tree = self._context.tree
        return None if tree is None else self._named_type(name, tree, self._context)

    def class_name(self, node: ast.Name | ast.Call) -> str | None:
        match node:
            case ast.Call(func=ast.Name(id=name)):
                return name
            case ast.Name():
                found = self._settled_name(node.id, node, self._context)
            case _:
                return None
        match found:
            case _Name(context=owner, nodes=[ast.Name() as target]):
                pass
            case _:
                return None
        match owner.parents.get(target):
            case (
                ast.Assign(targets=[_], value=ast.Call(func=ast.Name(id=name)))
                | ast.AnnAssign(annotation=ast.Name(id="Final"), value=ast.Call(func=ast.Name(id=name)))
                | ast.AnnAssign(annotation=ast.Subscript(value=ast.Name(id="Final"), slice=ast.Name(id=name)))
            ):
                return name
            case _:
                return None

    def is_built_by_imported_type(self, node: ast.Name | ast.Call, name: str) -> bool:
        if self._context.tree is None or self._context.rebinds_names:
            return False
        match node:
            case ast.Call():
                built = Alias(self._context, node)
            case _:
                built = self.alias_value(node, self._context)
        match built:
            case Alias(context=owner, value=ast.Call(func=ast.Name() as callee)) if not owner.rebinds_names:
                made = self._import_source(callee.id, callee, owner)
            case _:
                return False
        return (
            made is not None
            and made == self._import_source(name, self._context.tree, self._context)
            and (_names_a_type(callee.id, owner) or _names_a_type(name, self._context))
        )

    def _import_source(self, name: str, at: ast.AST, context: PythonFileContext) -> _ImportSource | None:
        match self._settled_name(name, at, context):
            case _Name(context=owner, nodes=[ast.alias() as alias]):
                pass
            case _:
                return None
        match owner.parents.get(alias):
            case ast.ImportFrom(module=str() as module, level=0):
                return _ImportSource(module, alias.name)
            case _:
                return None

    def _value(self, node: ast.expr, context: PythonFileContext) -> KnownType | None:
        if node in self._active or len(self._active) >= _MAX_DEPTH:
            return None
        self._active.add(node)
        try:
            return self._written_value(node, context)
        finally:
            self._active.discard(node)

    def _written_value(self, node: ast.expr, context: PythonFileContext) -> KnownType | None:
        match node:
            case ast.Constant(value=value):
                return KnownType(_NOTHING) if value is None else self._scalar(type(value).__name__)
            case ast.JoinedStr():
                return _STR
            case ast.Name():
                return self._name_value(node, context)
            case ast.Attribute():
                return self._attribute(node, context)
            case ast.Call():
                return self._call(node, context)
            case ast.Await(value=ast.Call() as call):
                return self._awaited(call, context)
            case ast.Subscript():
                return self._entry(node, context)
            case ast.BoolOp(op=ast.Or(), values=[first, ast.Dict(keys=[])]):
                known = self._value(first, context)
                return None if known is None else known.without_none
            case ast.IfExp(body=body, orelse=orelse):
                return self._same([body, orelse], context)
            case ast.NamedExpr(value=value):
                return self._value(value, context)
            case _:
                return self._display(node, context)

    def _display(self, node: ast.expr, context: PythonFileContext) -> KnownType | None:
        match node:
            case ast.Dict(keys=[_, *_] as keys, values=values):
                return self._built("dict", [self._same(keys, context), self._joined(values, context)])
            case ast.DictComp(key=key, value=value):
                return self._built("dict", [self._value(key, context), self._value(value, context)])
            case ast.List(elts=[_, *_] as elements):
                return self._built("list", [self._element(elements, context)])
            case ast.Set(elts=elements):
                return self._built("set", [self._same(elements, context)])
            case ast.Tuple(elts=[_, *_] as elements):
                return self._built("tuple", [self._value(element, context) for element in elements])
            case ast.ListComp(elt=element):
                return self._built("list", [self._value(element, context)])
            case ast.SetComp(elt=element):
                return self._built("set", [self._value(element, context)])
            case _:
                return None

    @staticmethod
    def _built(head: str, parts: Sequence[KnownType | None]) -> KnownType | None:
        known = tuple(part for part in parts if part is not None)
        return KnownType(head, known) if len(known) == len(parts) else None

    @staticmethod
    def _scalar(name: str) -> KnownType | None:
        return KnownType(name) if name in _SCALARS else None

    def _same(self, nodes: Sequence[ast.expr | None], context: PythonFileContext) -> KnownType | None:
        found = {None if node is None else self._value(node, context) for node in nodes}
        return found.pop() if len(found) == 1 else None

    def _element(self, nodes: Sequence[ast.expr], context: PythonFileContext) -> KnownType | None:
        found = {
            self._items(node.value, context) if isinstance(node, ast.Starred) else self._value(node, context)
            for node in nodes
        }
        return found.pop() if len(found) == 1 else None

    def _joined(self, nodes: Sequence[ast.expr], context: PythonFileContext) -> KnownType | None:
        found = [self._value(node, context) for node in nodes]
        known = [item for item in found if item is not None]
        return _union(known) if len(known) == len(found) else None

    def _name_value(self, node: ast.Name, context: PythonFileContext) -> KnownType | None:
        found = self._settled_name(node.id, node, context)
        if found is None or not found.nodes:
            return None
        return self._agreed(found.nodes, found.context)

    def _agreed(self, sites: Sequence[ast.AST], context: PythonFileContext) -> KnownType | None:
        declared = [
            site for site in sites if isinstance(site, ast.arg) or isinstance(context.parents.get(site), ast.AnnAssign)
        ]
        types = {self._binding(site, context) for site in declared or sites}
        return types.pop() if len(types) == 1 else None

    def _binding(self, site: ast.AST, context: PythonFileContext) -> KnownType | None:
        match site:
            case ast.arg():
                return self._parameter(site, context)
            case ast.Name(ctx=ast.Store()) | ast.Attribute(ctx=ast.Store()):
                return self._target(site, context)
            case _:
                return None

    def _parameter(self, site: ast.arg, context: PythonFileContext) -> KnownType | None:
        arguments = context.parents.get(site)
        if not isinstance(arguments, ast.arguments) or site in {arguments.vararg, arguments.kwarg}:
            return None
        if site.annotation is not None:
            return self._annotation(site.annotation, context)
        function = context.parents.get(arguments)
        owner = context.parents.get(function) if isinstance(function, _FUNCTIONS) else None
        first = next(iter((*arguments.posonlyargs, *arguments.args)), None)
        if (
            isinstance(owner, ast.ClassDef)
            and isinstance(function, _FUNCTIONS)
            and site is first
            and not any(unqualified_name(item) in {"classmethod", "staticmethod"} for item in function.decorator_list)
            and function.name not in {"__class_getitem__", "__init_subclass__", "__new__"}
        ):
            return self._class(owner, context)
        return None

    def _target(self, site: ast.expr, context: PythonFileContext) -> KnownType | None:
        match context.parents.get(site):
            case ast.Assign(targets=[target], value=value) if target is site:
                return self._value(value, context)
            case ast.AnnAssign(annotation=annotation, value=value):
                if unqualified_name(annotation) == "Final" and isinstance(annotation, ast.Name | ast.Attribute):
                    return None if value is None else self._value(value, context)
                return self._annotation(annotation, context)
            case ast.NamedExpr(value=value):
                return self._value(value, context)
            case (
                ast.For(target=target, iter=iterable) | ast.comprehension(target=target, iter=iterable, is_async=0)
            ) if target is site:
                return self._items(iterable, context)
            case ast.Tuple() as pair:
                return self._part(pair, site, context)
            case _:
                return None

    def _part(self, pair: ast.Tuple, site: ast.expr, context: PythonFileContext) -> KnownType | None:
        if any(isinstance(item, ast.Starred) for item in pair.elts):
            return None
        match self._target(pair, context):
            case KnownType(head="tuple", args=args) if len(args) == len(pair.elts) and args[-1].head != _REST:
                return args[pair.elts.index(site)]
            case _:
                return None

    def _items(self, iterable: ast.expr, context: PythonFileContext) -> KnownType | None:
        match iterable:
            case ast.Call(func=ast.Name(id="enumerate") as callee, args=[inner, *_]) if self._is_builtin(
                callee, context
            ):
                return self._built("tuple", [_INT, self._items(inner, context)])
            case ast.Call(func=ast.Name(id="zip") as callee, args=[_, *_] as inners) if self._is_builtin(
                callee, context
            ) and not any(isinstance(inner, ast.Starred) for inner in inners):
                return self._built("tuple", [self._items(inner, context) for inner in inners])
            case ast.Call(func=ast.Name(id="reversed" | "iter") as callee, args=[inner]) if self._is_builtin(
                callee, context
            ):
                return self._items(inner, context)
            case ast.GeneratorExp(elt=element):
                return self._value(element, context)
            case _:
                known = self._value(iterable, context)
                return None if known is None else known.item

    def _entry(self, node: ast.Subscript, context: PythonFileContext) -> KnownType | None:
        if (known := self._value(node.value, context)) is None:
            return None
        match known, node.slice:
            case KnownType(head="str"), _:
                return _STR
            case KnownType(head="list" | "Sequence"), ast.Slice():
                return known
            case KnownType(head="tuple", args=args), ast.Constant(value=int() as place) if (
                0 <= place < len(args) and args[-1].head != _REST
            ):
                return args[place]
            case KnownType(head="tuple", args=[only, KnownType(head="...")]), ast.Constant(value=int()):
                return only
            case KnownType(head=head, args=[_, value]), _ if head in MAPPINGS:
                return value
            case KnownType(head=head, args=[value]), index if head in _INDEXED and not isinstance(index, ast.Slice):
                return value
            case _:
                return None

    def _attribute(self, node: ast.Attribute, context: PythonFileContext) -> KnownType | None:
        if isinstance(node.value, ast.Name) and (owner := self._class_named(node.value, context)) is not None:
            return self._class(owner.node, owner.context) if _is_enum_member(owner, node.attr) else None
        known = self._value(node.value, context)
        if known is not None and known.head in _PATHS:
            return _path_part(known, node.attr)
        site = None if known is None else self.class_of(known)
        found = None if site is None else self._field(site, node.attr, hops=0)
        declared = None if found is None else self.class_of(found)
        return None if declared is not None and _is_descriptor(declared) else found

    def _field(self, site: ClassSite, name: str, *, hops: int) -> KnownType | None:
        match site.context.binding_inventory.bindings.get(site.node, {}).get(name, ()):
            case [ast.Name() as target] if isinstance(site.context.parents.get(target), ast.AnnAssign):
                return self._target(target, site.context)
            case [ast.FunctionDef(decorator_list=[decorator], returns=ast.expr() as returns)] if (
                unqualified_name(decorator) in _PROPERTIES
            ):
                return self._annotation(returns, site.context)
            case [_, *_]:
                return None
            case _:
                pass
        if written := own_writes(name, site):
            is_declared = any(isinstance(site.context.parents.get(target), ast.AnnAssign) for target in written)
            return self._agreed(written, site.context) if is_declared or self._is_final(site) else None
        match site.node.bases:
            case [ast.Name() as base] if hops < _MAX_HOPS and (parent := self._class_named(base, site.context)):
                return self._field(parent, name, hops=hops + 1)
            case _:
                return None

    def _is_final(self, site: ClassSite) -> bool:
        return not site.node.bases and any(
            self.origin(item, site.context) in _FINAL for item in site.node.decorator_list
        )

    def _call(self, node: ast.Call, context: PythonFileContext) -> KnownType | None:
        match node.func, self._callee(node.func, context):
            case _, _Name(context=owner, nodes=[ast.FunctionDef() as function]):
                return self._returned(function, owner)
            case _, _Name(context=owner, nodes=[ast.ClassDef() as declaration]):
                return self._class(declaration, owner) if self._builds_itself(declaration, owner) else None
            case _, _Name(context=owner, nodes=[ast.Name() as target]):
                return self._new_type(target, owner)
            case callee, _Name(nodes=[ast.alias()]) if (origin := self.origin(callee, context)) in _PATHS:
                return KnownType(origin)
            case _, _Name() as found if _is_proxy(found) and len(node.args) == 1:
                known = self._value(node.args[0], context)
                return None if known is None or known.head not in MAPPINGS else KnownType(_PROXY, known.args)
            case ast.Name(id=name), _Name(nodes=[]):
                return self._builtin_call(name, node, context)
            case ast.Attribute(value=receiver, attr=name), None:
                known = self._value(receiver, context)
                return None if known is None else _builtin_method(known, name)
            case _:
                return None

    def _awaited(self, node: ast.Call, context: PythonFileContext) -> KnownType | None:
        match self._callee(node.func, context):
            case _Name(context=owner, nodes=[ast.AsyncFunctionDef() as function]):
                return self._returned(function, owner)
            case _:
                return None

    def _callee(self, callee: ast.expr, context: PythonFileContext) -> _Name | None:
        match callee:
            case ast.Name(id=name):
                return self._settled_name(name, callee, context)
            case ast.Attribute(value=receiver, attr=name) if (known := self._value(receiver, context)) is not None:
                if (site := self.class_of(known)) is None:
                    return None
                nodes = site.context.binding_inventory.bindings.get(site.node, {}).get(name)
                return None if nodes is None else _Name(site.context, nodes)
            case _:
                return None

    def _returned(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
    ) -> KnownType | None:
        if (
            function.returns is None
            or function.type_params
            or any(self.origin(item, context) not in _TRUTHFUL for item in function.decorator_list)
        ):
            return None
        return self._annotation(function.returns, context)

    def _builtin_call(self, name: str, node: ast.Call, context: PythonFileContext) -> KnownType | None:
        match name, node.args:
            case (("str" | "int" | "float" | "bool" | "bytes"), _):
                return KnownType(name)
            case "repr" | "chr", _:
                return _STR
            case "len" | "ord", _:
                return _INT
            case "sorted", [inner]:
                return self._built("list", [self._items(inner, context)])
            case (("list" | "set" | "frozenset"), [inner]):
                return self._built(name, [self._items(inner, context)])
            case "tuple", [inner]:
                return self._built(name, [self._items(inner, context), KnownType(_REST)])
            case "dict", [inner] if not node.keywords:
                match self._value(inner, context):
                    case KnownType(head=head, args=[_, _] as args) if head in MAPPINGS:
                        return KnownType(name, tuple(args))
                    case _:
                        return None
            case "range", _:
                return KnownType(name)
            case _:
                return None

    def _annotation(self, node: ast.expr, context: PythonFileContext) -> KnownType | None:
        if node in self._active or len(self._active) >= _MAX_DEPTH:
            return None
        self._active.add(node)
        try:
            return self._written_type(node, node, context)
        finally:
            self._active.discard(node)

    def _written_type(self, node: ast.expr, at: ast.AST, context: PythonFileContext) -> KnownType | None:
        match node:
            case ast.Constant(value=None):
                return KnownType(_NOTHING)
            case ast.Constant(value=value) if value is ...:
                return KnownType(_REST)
            case ast.Constant(value=str() as text) if _TYPE_WORDS.fullmatch(text):
                try:
                    return self._written_type(ast.parse(text.strip(), mode="eval").body, at, context)
                except SyntaxError:
                    return None
            case ast.Name(id=name):
                return self._named_type(name, at, context)
            case ast.BinOp(left=left, op=ast.BitOr(), right=right):
                sides = [self._written_type(side, at, context) for side in (left, right)]
                known = [side for side in sides if side is not None]
                return _union(known) if len(known) == _PAIR else None
            case ast.Subscript(value=ast.Name(id=name), slice=inner):
                return self._applied(self._head(name, at, context), inner, at, context)
            case _:
                return None

    def _applied(self, head: str | None, inner: ast.expr, at: ast.AST, context: PythonFileContext) -> KnownType | None:
        parts = inner.elts if isinstance(inner, ast.Tuple) else [inner]
        if head == _LITERAL:
            return _literals(parts)
        if head in _WRAPPERS:
            return self._written_type(parts[0], at, context)
        known = [self._written_type(part, at, context) for part in parts]
        settled = tuple(part for part in known if part is not None)
        if head is None or len(settled) != len(known):
            return None
        match head:
            case "Optional":
                return _union([*settled, KnownType(_NOTHING)])
            case "Union":
                return _union(settled)
            case _:
                return KnownType(head, settled)

    def _head(self, name: str, at: ast.AST, context: PythonFileContext) -> str | None:
        match self._found(name, at, context):
            case _Name(nodes=[]) if name in _BUILTIN_COLLECTIONS:
                return name
            case _Name(context=owner, nodes=[ast.alias(name=word) as alias]):
                statement = owner.parents.get(alias)
                module = statement.module if isinstance(statement, ast.ImportFrom) and not statement.level else None
                return word if word in _HEADS_BY_MODULE.get(module or "", ()) else None
            case _:
                return None

    def _named_type(self, name: str, at: ast.AST, context: PythonFileContext) -> KnownType | None:
        if (found := self._settled_name(name, at, context)) is None:
            return None
        match found.nodes:
            case []:
                return self._scalar(name)
            case [ast.ClassDef() as declaration]:
                return self._class(declaration, found.context)
            case [ast.alias(name=word) as alias]:
                statement = found.context.parents.get(alias)
                module = statement.module if isinstance(statement, ast.ImportFrom) and not statement.level else None
                if module is None or word in _TYPING_WORDS:
                    return None
                known = word in _PLAIN_CLASSES.get(module, ())
                return KnownType(f"{module}.{word}" if known else f"{_UNREAD}{module}.{word}")
            case [ast.Name() as target]:
                match found.context.parents.get(target):
                    case ast.TypeAlias(type_params=[], value=value) if value in self._active:
                        known = KnownType(f"{_REPEATED}{found.context.path.absolute()}:{name}")
                    case ast.TypeAlias(type_params=[], value=value) | ast.Assign(targets=[_], value=value):
                        known = self._annotation(value, found.context) or self._new_type(target, found.context)
                    case _:
                        known = None
                return known or KnownType(f"{_UNREAD}{found.context.path.absolute()}:{name}")
            case _:
                return None

    def _new_type(self, target: ast.Name, context: PythonFileContext) -> KnownType | None:
        match context.parents.get(target):
            case ast.Assign(targets=[_], value=ast.Call(func=ast.Name(id=word) as callee, args=[_, base])) if (
                self._head(word, callee, context) == "NewType"
            ):
                known = self._annotation(base, context)
                if known is None or not known.is_never_none:
                    return None
                head = f"{context.path.absolute()}:{target.id}"
                self._new_types[head] = known
                return KnownType(head)
            case _:
                return None

    def _class(self, node: ast.ClassDef, context: PythonFileContext) -> KnownType | None:
        if node.type_params or any(isinstance(base, ast.Subscript) for base in node.bases):
            return None
        members = context.binding_inventory.bindings.get(node, {})
        fits_none = any(self.origin(base, context) in _PROTOCOLS for base in node.bases) and (
            len(node.bases) > 1 or all(name in _NONE_MEMBERS for name in members)
        )
        head = f"{_UNREAD if fits_none else ''}{context.path.absolute()}:{node.lineno}:{node.name}"
        self._classes[head] = ClassSite(context, node)
        return KnownType(head)

    def _builds_itself(self, node: ast.ClassDef, context: PythonFileContext, *, hops: int = 0) -> bool:
        return (
            hops <= _MAX_HOPS
            and not node.keywords
            and _returns_itself(node, _SELF if hops else _SELF | {node.name}, context)
            and all(self._keeps_the_class(item, context) for item in node.decorator_list)
            and all(self._base_builds_itself(base, context, hops) for base in node.bases)
        )

    def _base_builds_itself(self, base: ast.expr, context: PythonFileContext, hops: int) -> bool:
        if not isinstance(base, ast.Name):
            return self.origin(base, context) in _PLAIN_BASES
        match self._settled_name(base.id, base, context):
            case _Name(context=owner, nodes=[ast.ClassDef() as declaration]):
                return self._builds_itself(declaration, owner, hops=hops + 1)
            case _Name(nodes=[]):
                return isinstance(vars(builtins).get(base.id), type) and base.id != "type"
            case _:
                return self.origin(base, context) in _PLAIN_BASES

    def _keeps_the_class(self, decorator: ast.expr, context: PythonFileContext) -> bool:
        written = decorator.func if isinstance(decorator, ast.Call) else decorator
        return self.origin(written, context) in _KEEPING_DECORATORS

    def origin(self, node: ast.expr, context: PythonFileContext) -> str | None:
        match node:
            case ast.Name(id=name):
                field = ""
            case ast.Attribute(value=ast.Name(id=name), attr=attribute):
                field = f".{attribute}"
            case _:
                return None
        match self._settled_name(name, node, context):
            case _Name(context=owner, nodes=[ast.alias(name=word) as alias]):
                pass
            case _:
                return None
        match owner.parents.get(alias):
            case ast.ImportFrom(module=str() as module, level=0):
                return f"{module}.{word}{field}"
            case ast.Import():
                return f"{word}{field}"
            case _:
                return None

    def _class_named(self, node: ast.Name, context: PythonFileContext) -> ClassSite | None:
        match self._settled_name(node.id, node, context):
            case _Name(context=owner, nodes=[ast.ClassDef() as declaration]):
                return ClassSite(owner, declaration)
            case _:
                return None

    def _is_builtin(self, node: ast.Name, context: PythonFileContext) -> bool:
        match self._found(node.id, node, context):
            case _Name(nodes=[]):
                return True
            case _:
                return False

    def _settled_name(self, name: str, at: ast.AST, context: PythonFileContext) -> _Name | None:
        found = self._found(name, at, context)
        for _ in range(_MAX_HOPS):
            match found:
                case _Name(context=owner, nodes=[ast.alias() as alias]):
                    pass
                case _:
                    return found
            if (following := self._imported(alias, owner)) is None:
                return found
            if following.tree is None or (
                self._refuses_rebinding and ("__getattr__" in following.source or following.rebinds_names)
            ):
                return None
            found = self._found(alias.name, following.tree, following)
        return None

    def _imported(self, alias: ast.alias, context: PythonFileContext) -> PythonFileContext | None:
        statement = context.parents.get(alias)
        if not isinstance(statement, ast.ImportFrom):
            return None
        session = context.session
        path = session.local_source.resolve_module(
            context.path, statement.module, statement.level, facts=session.first_party
        )
        if path is None and session.project is None and session.source_inputs is None and not statement.level:
            path = self._elsewhere(statement.module or "", context.path)
        elif path is not None and not statement.level and not self._is_certain(context.path, statement.module, path):
            return None
        module = None if path is None else session.local_source.read_module(path)
        return None if module is None else self._module(module.path, module.source)

    def _is_certain(self, path: Path, module: str | None, found: Path) -> bool:
        key = (path.parent, module or "", found)
        if key not in self._certain:
            self._certain[key] = is_only_module(path, module or "", found)
        return self._certain[key]

    def _elsewhere(self, module: str, path: Path) -> Path | None:
        if module not in self._files:
            self._files[module] = module_file(path, module)
        return self._files[module]

    def _module(self, path: Path, source: str) -> PythonFileContext:
        if path not in self._modules:
            self._modules[path] = PythonFileContext(path, source, self._context.session)
        self._read.add(path)
        return self._modules[path]

    def _found(self, name: str, at: ast.AST, context: PythonFileContext) -> _Name | None:
        inventory = context.binding_inventory
        if (
            context.tree is None
            or context.has_wildcard_import
            or name in inventory.external_bindings
            or name in context.type_parameter_names
        ):
            return None
        node: ast.AST | None = at
        while node is not None:
            if isinstance(node, _FUNCTION_SCOPES) and (nodes := inventory.bindings.get(node, {}).get(name)):
                return _Name(context, nodes)
            above = context.parents.get(node)
            if isinstance(above, ast.ClassDef) and node in above.body and name in inventory.bindings.get(above, {}):
                return None
            node = above
        nodes = inventory.bindings.get(context.tree, {}).get(name, ())
        return None if name in inventory.mutated else _Name(context, nodes)


def _builtin_method(known: KnownType, name: str) -> KnownType | None:
    match known:
        case KnownType(head="str") if name in _TEXT_TO_TEXT:
            return _STR
        case KnownType(head=head) if head in _PATHS and name in _PATH_TO_PATH:
            return known
        case KnownType(head="str") if name in _TEXT_TO_LIST:
            return KnownType("list", (_STR,))
        case KnownType(head=head, args=[key, value]) if head in MAPPINGS:
            views = {"items": KnownType("tuple", (key, value)), "keys": key, "values": value}
            return KnownType("Iterable", (views[name],)) if name in views else None
        case _:
            return None


def _path_part(path: KnownType, name: str) -> KnownType | None:
    match name:
        case "parent":
            return path
        case "parents":
            return KnownType("Sequence", (path,))
        case "name" | "stem" | "suffix":
            return _STR
        case _:
            return None


def _is_settled_member(scope: ast.AST, name: str, context: PythonFileContext, *, absent: bool) -> bool:
    inventory = context.binding_inventory
    if name in inventory.mutated or replaces_attribute(name, context):
        return False
    match inventory.bindings.get(scope, {}).get(name, ()):
        case []:
            return absent
        case [ast.FunctionDef(decorator_list=items) | ast.AsyncFunctionDef(decorator_list=items)]:
            return isinstance(scope, ast.Module) or all(unqualified_name(item) in _PLAIN_LOOKUPS for item in items)
        case [ast.ClassDef() | ast.alias()]:
            return True
        case _:
            return False


def _literals(parts: Sequence[ast.expr]) -> KnownType | None:
    values = [part.value for part in parts if isinstance(part, ast.Constant)]
    literals = [KnownType(_LITERAL, (KnownType(repr(value)),)) for value in values if value is not None]
    return _union(literals) if literals and len(literals) == len(parts) else None


def _is_proxy(found: _Name) -> bool:
    match found.nodes:
        case [ast.alias(name="MappingProxyType") as alias]:
            statement = found.context.parents.get(alias)
            return isinstance(statement, ast.ImportFrom) and statement.module == "types"
        case _:
            return False


def _returns_itself(node: ast.ClassDef, names: frozenset[str], context: PythonFileContext) -> bool:
    match context.binding_inventory.bindings.get(node, {}).get("__new__", ()):
        case []:
            return True
        case [ast.FunctionDef(decorator_list=[], returns=ast.expr() as returns) as method]:
            return method in node.body and unqualified_name(returns) in names
        case _:
            return False


def _is_descriptor(site: ClassSite) -> bool:
    return "__get__" in site.context.binding_inventory.bindings.get(site.node, {})


def _names_a_type(name: str, context: PythonFileContext) -> bool:
    return any(
        name in _bare_type_names(annotation)
        for node in context.nodes(ast.arg, ast.AnnAssign, ast.FunctionDef, ast.AsyncFunctionDef)
        if (annotation := node.returns if isinstance(node, _FUNCTIONS) else node.annotation) is not None
    )


def _bare_type_names(annotation: ast.expr) -> set[str]:
    match annotation:
        case ast.Name(id=name):
            return {name}
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            return _bare_type_names(left) | _bare_type_names(right)
        case ast.Subscript(value=ast.Name(id=head), slice=inner) if head not in _WRAPPERS | {_LITERAL}:
            parts = inner.elts if isinstance(inner, ast.Tuple) else [inner]
            return {name for part in parts for name in _bare_type_names(part)}
        case _:
            return set()


def _is_enum_member(site: ClassSite, name: str) -> bool:
    return (
        any(unqualified_name(base) in {"Enum", "IntEnum", "StrEnum"} for base in site.node.bases)
        and not name.startswith("_")
        and any(
            isinstance(item, ast.Assign)
            and any(isinstance(target, ast.Name) and target.id == name for target in item.targets)
            for item in site.node.body
        )
    )


def own_writes(name: str, site: ClassSite) -> list[ast.Attribute]:
    return [target for target in site.context.nodes(ast.Attribute) if _writes_own(target, name, site)]


def _writes_own(target: ast.Attribute, name: str, site: ClassSite) -> bool:
    match target:
        case ast.Attribute(value=ast.Name(id="self"), attr=attr, ctx=ast.Store()) if attr == name:
            pass
        case _:
            return False
    node: ast.AST | None = target
    while node is not None and not isinstance(node, ast.ClassDef):
        node = site.context.parents.get(node)
    return node is site.node
