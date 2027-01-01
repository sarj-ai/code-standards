import ast
from functools import cached_property
import re
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import files_with_any_word, is_in_a_repository
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._ast_index import nodes, parent_map, walk as walk_ast
from sarj_python_lint.rules._declared_types import DeclaredTypes


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PYTHON_SUFFIXES: Final = frozenset({".py", ".pyi"})
_NOTEBOOK_SUFFIX: Final = ".ipynb"
_CLASS_CHECKS: Final = frozenset({"isinstance", "issubclass", "cast"})
_PLAIN_BASES: Final = frozenset({"object", "ABC", "Protocol", "Generic"})
_KNOWN_BASES: Final = frozenset(
    {"abc.ABC", "pydantic.BaseModel", "typing.Generic", "typing.Protocol", "typing_extensions.Protocol"}
)
_MODEL_PREFIX: Final = "model_"
_DATACLASS: Final = "dataclasses.dataclass"
_BASE_DECORATORS: Final = frozenset(
    {
        _DATACLASS,
        "typing.final",
        "typing.runtime_checkable",
        "typing_extensions.final",
        "typing_extensions.runtime_checkable",
    }
)
_READS_METHODS: Final = re.compile(
    r"__(?:annotate|annotations|init_subclass|getattribute)__|\bget_(?:type_hints|annotations)\b|\bsignature\b"
)
_MOST_BASES: Final = 8
_NAMESPACE_READERS: Final = frozenset({"vars", "dir", "getmembers", "__dict__"})
_PLAIN_HEADS: Final = frozenset(
    {
        *("AsyncGenerator", "AsyncIterable", "AsyncIterator", "Awaitable", "Callable", "Collection", "Coroutine"),
        *(
            "Dict",
            "Generator",
            "Iterable",
            "Iterator",
            "List",
            "Mapping",
            "Optional",
            "Sequence",
            "Tuple",
            "Type",
            "Union",
        ),
        *("dict", "frozenset", "list", "set", "tuple", "type"),
    }
)
_CONSTRUCTOR: Final = "__init__"
_MOST_FILES: Final = 1000
_MOST_CLASS_FILES: Final = 80


@final
class ClassUses:
    def __init__(self, context: PythonFileContext, methods: Sequence[ast.AST], values: Sequence[str]) -> None:
        self._values = sorted(set(values))
        self._context = context
        self._methods = methods
        self._trees: dict[str, Sequence[ast.Module] | None] = {}
        self._named: dict[str, bool] = {}
        self._types = DeclaredTypes(context)

    def only_calls(self, owner: ast.ClassDef, method: str) -> bool:
        tree = self._context.tree
        if (
            tree is None
            or not self._is_plain(owner, method)
            or (sources := self._sources) is None
            or (method != _CONSTRUCTOR and any(map(_value_use(method).search, (self._context.source, *sources))))
        ):
            return False
        if owner.name not in self._trees:
            self._trees[owner.name] = _parsed([text for text in sources if owner.name in text])
        trees = self._trees[owner.name]
        return trees is not None and not any(_escapes(other, owner.name) for other in (tree, *trees))

    def is_never_a_value(self, name: str) -> bool:
        if (sources := self._value_sources) is None:
            return False
        if name not in self._named:
            trees = _parsed([text for text in sources if name in text])
            self._named[name] = trees is not None and not any(
                _is_passed_on(tree, name)
                for tree in trees
                if not name.startswith("_") or _takes_from_a_module(tree, name)
            )
        return self._named[name]

    def is_never_a_value_here(self, name: str) -> bool:
        return self._context.tree is not None and not _is_passed_on(self._context.tree, name)

    def inherits_plainly(self, owner: ast.ClassDef) -> bool:
        return self._has_known_bases(owner, self._context, 0)

    def _is_plain(self, owner: ast.ClassDef, method: str) -> bool:
        if method.startswith("__") and method != _CONSTRUCTOR:
            return False
        if method == _CONSTRUCTOR or method.startswith(_MODEL_PREFIX):
            return not owner.decorator_list and has_plain_bases(owner)
        return all(
            self._decorator(item, self._context) == _DATACLASS for item in owner.decorator_list
        ) and self.inherits_plainly(owner)

    def _has_known_bases(self, owner: ast.ClassDef, context: PythonFileContext, depth: int) -> bool:
        return not owner.keywords and all(
            _is_plain_base(base)
            or self._types.origin(base.value if isinstance(base, ast.Subscript) else base, context) in _KNOWN_BASES
            or (depth < _MOST_BASES and self._is_known_base(base, context, depth))
            for base in owner.bases
        )

    def _is_known_base(self, base: ast.expr, context: PythonFileContext, depth: int) -> bool:
        if (site := self._types.bare_class(base, context)) is None or (tree := site.context.tree) is None:
            return False
        return (
            all(self._decorator(item, site.context) in _BASE_DECORATORS for item in site.node.decorator_list)
            and _READS_METHODS.search(site.context.source) is None
            and not any(map(_reads_a_namespace, nodes(tree, ast.Name, ast.Attribute, ast.Call)))
            and self._has_known_bases(site.node, site.context, depth + 1)
        )

    def _decorator(self, decorator: ast.expr, context: PythonFileContext) -> str | None:
        return self._types.origin(decorator.func if isinstance(decorator, ast.Call) else decorator, context)

    @cached_property
    def _sources(self) -> Sequence[str] | None:
        return sources_naming(self._words(), self._context)

    @cached_property
    def _value_sources(self) -> Sequence[str] | None:
        return sources_naming(self._values, self._context)

    def _words(self) -> Sequence[str]:
        words: set[str] = set()
        for method in self._methods:
            owner = self._context.parents.get(method)
            if isinstance(owner, ast.ClassDef) and isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
                words.update({owner.name, method.name} - {_CONSTRUCTOR})
        return sorted(words)


def has_plain_bases(owner: ast.ClassDef) -> bool:
    return not owner.keywords and all(map(_is_plain_base, owner.bases))


def _is_plain_base(base: ast.expr) -> bool:
    name = base.value if isinstance(base, ast.Subscript) else base
    return isinstance(name, ast.Name) and name.id in _PLAIN_BASES


def sources_naming(words: Sequence[str], context: PythonFileContext) -> Sequence[str] | None:
    if (
        (found := files_with_any_word(context.path, words)) is None
        or len(found) > _MOST_FILES
        or any(path.suffix == _NOTEBOOK_SUFFIX for path in found)
    ):
        return None
    try:
        return [read_python_source(path) for path in found if path.suffix in _PYTHON_SUFFIXES]
    except OSError, SyntaxError, ValueError:
        return None


def may_be_subclassed_elsewhere(name: str, context: PythonFileContext) -> bool:
    if not is_in_a_repository(context.path):
        return False
    if (sources := sources_naming((name,), context)) is None or (trees := _parsed(sources)) is None:
        return True
    return any(_is_passed_on(tree, name) for tree in trees)


def _parsed(sources: Sequence[str]) -> Sequence[ast.Module] | None:
    if len(sources) > _MOST_CLASS_FILES:
        return None
    try:
        return [ast.parse(source) for source in sources]
    except SyntaxError, ValueError, RecursionError:
        return None


def _value_use(method: str) -> re.Pattern[str]:
    return re.compile(rf"\.\s*{re.escape(method)}\b(?!\s*\()|[\"']{re.escape(method)}[\"']")


def _escapes(tree: ast.Module, owner: str) -> bool:
    mentions = [node for node in nodes(tree, ast.Name, ast.Attribute, ast.alias) if _mentions(node, owner)]
    parents = parent_map(tree)
    return (
        any(not _is_harmless(node, parents) for node in mentions)
        or any(_quotes(node, owner, parents) for node in nodes(tree, ast.Constant))
        or (
            (mentions != [] or any(node.name == owner for node in nodes(tree, ast.ClassDef)))
            and any(
                _reads_a_namespace(node) or _passes_a_class_on(node, parents)
                for node in nodes(tree, ast.Name, ast.Attribute, ast.Call)
            )
        )
    )


def _is_passed_on(tree: ast.Module, name: str) -> bool:
    parents = parent_map(tree)
    mentions = [node for node in nodes(tree, ast.Name, ast.Attribute, ast.alias) if _mentions(node, name)]
    path = re.compile(rf"[\w.]+:{re.escape(name)}")
    return (
        any(not _is_harmless(node, parents) or _is_cast(node, parents) for node in mentions)
        or any(
            _quotes(node, name, parents) or (isinstance(node.value, str) and path.fullmatch(node.value) is not None)
            for node in nodes(tree, ast.Constant)
        )
        or (mentions != [] and any(map(_reads_a_namespace, nodes(tree, ast.Name, ast.Attribute, ast.Call))))
    )


def _is_cast(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(node):
        case ast.Call(func=ast.Name(id="cast"), args=[_, value, *_]):
            return value is node
        case _:
            return False


def _takes_from_a_module(tree: ast.Module, name: str) -> bool:
    return any(
        _mentions(node, name)
        and not (
            isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in {"self", "cls"}
        )
        for node in nodes(tree, ast.Attribute, ast.alias)
    )


def _mentions(node: ast.Name | ast.Attribute | ast.alias, owner: str) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name) | ast.alias(name=name):
            return name == owner


def _quotes(node: ast.Constant, owner: str, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if (
        not isinstance(node.value, str)
        or re.search(rf"\b{re.escape(owner)}\b", node.value) is None
        or not _is_an_expression(node.value)
    ):
        return False
    match parents.get(node):
        case ast.Expr():
            return False
        case ast.List() | ast.Tuple() as names:
            match parents.get(names):
                case ast.Assign(targets=[ast.Name(id="__all__")]):
                    return False
                case _:
                    return True
        case _:
            return True


def _is_an_expression(text: str) -> bool:
    try:
        ast.parse(text.strip(), mode="eval")
    except SyntaxError, ValueError, RecursionError:
        return False
    return True


def _reads_a_namespace(node: ast.Name | ast.Attribute | ast.Call) -> bool:
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _NAMESPACE_READERS
        case ast.Call(func=ast.Name(id="getattr"), args=[_, key, *_]):
            return not isinstance(key, ast.Constant)
        case _:
            return False


def _passes_a_class_on(node: ast.Name | ast.Attribute | ast.Call, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    if isinstance(parent, ast.Attribute | ast.Compare) or (
        isinstance(parent, ast.Call) and (parent.func is node or _is_a_class_check(parent))
    ):
        return False
    match node:
        case ast.Name(id="cls" | "__class__") | ast.Attribute(attr="__class__"):
            return True
        case ast.Call(func=ast.Name(id="type"), args=[_]):
            return not isinstance(parent, ast.FormattedValue | ast.SetComp)
        case _:
            return False


def _is_a_class_check(call: ast.Call) -> bool:
    return isinstance(call.func, ast.Name) and call.func.id in _CLASS_CHECKS


def _is_harmless(node: ast.Name | ast.Attribute | ast.alias, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if isinstance(node, ast.alias):
        return node.asname in {None, node.name}
    if not isinstance(node.ctx, ast.Load):
        return False
    match parents.get(node):
        case ast.Call(func=function) as call:
            return function is node or (_is_a_class_check(call) and call.args != [])
        case ast.Attribute() as member:
            return isinstance(call := parents.get(member), ast.Call) and call.func is member
        case _:
            return _annotates(node, parents)


def _annotates(node: ast.expr, parents: Mapping[ast.AST, ast.AST]) -> bool:
    current: ast.AST = node
    while isinstance(parent := parents.get(current), ast.expr):
        current = parent
    if any(_carries_metadata(part) for part in walk_ast(current)):
        return False
    match parent:
        case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns):
            return returns is current
        case ast.AnnAssign(target=target, annotation=annotation, value=value):
            return annotation is current and (isinstance(target, ast.Attribute) or _is_plain_value(value, node))
        case ast.arg():
            return not _has_a_built_default(parent, parents)
        case _:
            return False


def _is_plain_value(value: ast.expr | None, owner: ast.expr) -> bool:
    match value:
        case None | ast.Constant() | ast.List(elts=[]) | ast.Dict(keys=[]):
            return True
        case ast.Call(func=function):
            return ast.dump(function) == ast.dump(owner)
        case _:
            return False


def _carries_metadata(part: ast.AST) -> bool:
    match part:
        case ast.Call():
            return True
        case ast.Subscript(value=ast.Name(id=head) | ast.Attribute(attr=head)):
            return head not in _PLAIN_HEADS
        case ast.Subscript():
            return True
        case _:
            return False


def _has_a_built_default(parameter: ast.arg, parents: Mapping[ast.AST, ast.AST]) -> bool:
    arguments = parents.get(parameter)
    if not isinstance(arguments, ast.arguments):
        return True
    defaults = [
        *zip(reversed([*arguments.posonlyargs, *arguments.args]), reversed(arguments.defaults), strict=False),
        *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
    ]
    return any(item is parameter and not isinstance(default, ast.Constant | None) for item, default in defaults)
