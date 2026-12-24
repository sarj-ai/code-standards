import ast
from dataclasses import dataclass
from functools import lru_cache
import re
from typing import TYPE_CHECKING, Final, Self

from sarj_rule_contracts import iter_source_files

from sarj_python_lint._instance_values import (
    RECEIVERS,
    Definitions,
    InstanceValues,
    encoded,
    parameters,
    refers_to,
    target_names,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import expression_root, terminal_name
from sarj_python_lint.rules.prefer_dataclass_slots import slots_fix


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import Diagnostic, Fix


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_SKIPPED_DIRECTORIES: Final = frozenset(
    {".git", ".venv", "venv", "node_modules", "__pycache__", ".uv-cache", ".mypy_cache", ".pytest_cache", ".ruff_cache"}
)
_DICT_ATTRIBUTES: Final = frozenset({"__dict__", "__weakref__"})
_BUILTIN_REFLECTION: Final = frozenset({"vars", "setattr", "delattr"})
_WRITERS: Final = frozenset({"setattr", "delattr", "__setattr__", "__delattr__", "spy"})
_STATE_MODULES: Final = frozenset({"weakref", "pickle", "cloudpickle", "dill", "joblib", "shelve"})
_RESTORES: Final = frozenset({"load", "loads"})
_REFLECTION: Final = encoded(
    _DICT_ATTRIBUTES | _BUILTIN_REFLECTION | _STATE_MODULES | {"__setattr__", "patch", "spy"},
)
_WORD: Final = re.compile(rb"[A-Za-z_][A-Za-z0-9_]*")
_CACHED_FILES: Final = 4096


@dataclass(frozen=True, slots=True)
class _Owner:
    name: str
    fields: frozenset[str]
    members: frozenset[str]

    @classmethod
    def of(cls, node: ast.ClassDef) -> Self:
        fields: set[str] = set()
        members: set[str] = set()
        for statement in node.body:
            match statement:
                case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation):
                    (members if refers_to(annotation, {"ClassVar"}) else fields).add(name)
                case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                    members.add(name)
                case ast.Assign(targets=targets):
                    members.update(target_names(targets))
                case _:
                    pass
        return cls(node.name, frozenset(fields), frozenset(members))

    def is_named_by(self, node: ast.expr) -> bool:
        return terminal_name(node) == self.name


def slots_fixes(context: PythonFileContext, diagnostic: Diagnostic) -> tuple[Fix, ...] | str:
    statements = () if context.tree is None else context.tree.body
    node = next(
        (item for item in statements if isinstance(item, ast.ClassDef) and item.lineno == diagnostic.line), None
    )
    if node is None or node.bases:
        return ()
    if (root := _repository_root(context.path)) is None:
        return diagnostic.fixes
    refusal = _refusal(context, node, root)
    return slots_fix(node, context) if refusal is None else refusal


def _refusal(context: PythonFileContext, node: ast.ClassDef, root: Path) -> str | None:
    owner = _Owner.of(node)
    if any(field.startswith("__") for field in owner.fields):
        return "a field name is private to the class"
    if (sources := _read_tree(root, own_path=context.path, own_source=context.source)) is None:
        return "a Python file of the repository can't be read"
    return _Usage(root, owner).refusal(sources)


def _repository_root(path: Path) -> Path | None:
    resolved = path.resolve()
    if not resolved.is_file():
        return None
    return next((parent for parent in resolved.parents if (parent / ".git").exists()), None)


def _read_tree(root: Path, *, own_path: Path, own_source: str) -> Mapping[Path, bytes] | None:
    own = own_path.resolve()
    sources: dict[Path, bytes] = {own: own_source.encode("utf-8")}
    try:
        for path in iter_source_files(root, suffixes=frozenset({".py", ".pyi"}), skip_dirs=_SKIPPED_DIRECTORIES):
            if path.resolve() != own:
                sources[path] = path.read_bytes()
    except OSError:
        return None
    return sources


class _Usage:
    def __init__(self, root: Path, owner: _Owner) -> None:
        self._root = root
        self._owner = owner
        self._carriers = Definitions()
        self._readers = Definitions()
        self._naming: dict[Path, ast.Module] = {}

    def refusal(self, sources: Mapping[Path, bytes]) -> str | None:
        for check in (self._class_use, self._index_readers, self._instance_use):
            for path, raw in sources.items():
                if (found := check(path, raw)) is not None:
                    return f"{path.relative_to(self._root).as_posix()}: {found}"
        return None

    def _class_use(self, path: Path, raw: bytes) -> str | None:
        name = self._owner.name
        if name.encode("utf-8") not in raw or name.encode("utf-8") not in _WORD.findall(raw):
            return None
        if (tree := _parse(raw)) is None:
            return "can't be parsed"
        self._naming[path] = tree
        self._carriers.add(path, _carrier_names(tree, name))
        return next(_class_uses(tree, self._owner), None)

    def _index_readers(self, path: Path, raw: bytes) -> str | None:
        if not _reflects(raw):
            return None
        if (names := _reading_functions(raw)) is None:
            return "can't be parsed"
        self._readers.add(path, names)
        return None

    def _instance_use(self, path: Path, raw: bytes) -> str | None:
        if path not in self._naming and not (
            self._carriers.may_be_used(raw) and (_reflects(raw) or self._readers.may_be_used(raw))
        ):
            return None
        words = frozenset(_WORD.findall(raw))
        instances = self._carriers.reachable(path, words) | {self._owner.name}
        if words.isdisjoint(encoded(instances | self._carriers.names)):
            return None
        if (tree := self._naming.get(path) or _parse(raw)) is None:
            return "can't be parsed"
        values = InstanceValues(tree, instances, attributes=self._carriers.names)
        uses = _InstanceUses(self._owner, tree, values, self._readers.reachable(path, words))
        return next(filter(None, map(uses.at, walk_ast(tree))), None)


class _InstanceUses:
    def __init__(self, owner: _Owner, tree: ast.Module, values: InstanceValues, readers: AbstractSet[str]) -> None:
        self._owner = owner
        self._values = values
        self._readers = readers
        self._state = _state_names(tree)
        self._weak = _weak_containers(tree, self._state)

    def at(self, node: ast.AST) -> str | None:
        match node:
            case ast.Subscript(value=container, slice=key) if terminal_name(container) in self._weak:
                return f"line {node.lineno} references instances weakly" if self._values.is_derived(key) else None
            case ast.Attribute(attr=attr, value=receiver) if attr in _DICT_ATTRIBUTES:
                return f"line {node.lineno} reads {attr}" if self._values.is_derived(receiver) else None
            case ast.Attribute(attr=attr, value=receiver, ctx=ast.Store() | ast.Del()):
                return (
                    f"line {node.lineno} sets {attr}, which is not a field"
                    if self._is_foreign(attr, receiver)
                    else None
                )
            case ast.Call():
                return self._reflection(node) or self._write(node) or self._handover(node)
            case _:
                return None

    def _is_foreign(self, attr: str, receiver: ast.expr) -> bool:
        return (
            attr not in self._owner.fields
            and not self._owner.is_named_by(receiver)
            and self._values.is_instance(receiver)
        )

    def _reflection(self, node: ast.Call) -> str | None:
        function = terminal_name(node.func)
        arguments = _arguments(node)
        if isinstance(node.func, ast.Attribute) and terminal_name(node.func.value) in self._weak:
            found = "references instances weakly"
        elif expression_root(node.func) in self._state and function not in _RESTORES:
            found = f"keeps or references instances with {function}"
        elif function == "vars" or (
            function in {"getattr", "hasattr"} and not _DICT_ATTRIBUTES.isdisjoint(_texts(node))
        ):
            found = "reads __dict__"
        else:
            return None
        return f"line {node.lineno} {found}" if self._values.any_derived(arguments) else None

    def _handover(self, node: ast.Call) -> str | None:
        function = terminal_name(node.func)
        arguments = _arguments(node)
        if function in self._readers:
            found = f"calls {function}, which reads or sets attributes by name"
        elif any(terminal_name(value) in _BUILTIN_REFLECTION | self._readers for value in arguments):
            found = "passes on a function that reads attributes by name"
        else:
            return None
        return f"line {node.lineno} {found}" if self._values.any_derived(arguments) else None

    def _write(self, node: ast.Call) -> str | None:
        match node:
            case ast.Call(func=ast.Name(id="patch") | ast.Attribute(attr="patch"), args=[target, *_]) if isinstance(
                target, ast.Constant
            ):
                pass
            case ast.Call(func=ast.Attribute(attr="object" | "multiple", value=patch), args=[target, *_]) if (
                terminal_name(patch) == "patch"
            ):
                pass
            case ast.Call(func=function, args=[target, *_]) if terminal_name(function) in _WRITERS:
                pass
            case _:
                return None
        if isinstance(target, ast.Constant):
            return self._write_by_path(node, target.value)
        return self._write_on(node, target)

    def _write_by_path(self, node: ast.Call, path: object) -> str | None:
        if not isinstance(path, str) or self._owner.name in path:
            return None
        attribute = path.rpartition(".")[2]
        return (
            f"line {node.lineno} may replace {attribute} on an instance" if attribute in self._owner.members else None
        )

    def _write_on(self, node: ast.Call, target: ast.expr) -> str | None:
        match node.args:
            case [_, ast.Constant(value=str() as attribute), *_]:
                pass
            case _:
                return (
                    f"line {node.lineno} sets an attribute by a computed name"
                    if self._values.is_derived(target)
                    else None
                )
        is_field = attribute in self._owner.fields
        if self._owner.is_named_by(target):
            return f"line {node.lineno} replaces a field on the class" if is_field else None
        if is_field or not (attribute in self._owner.members or _allows_unknown_attribute(node)):
            return None
        return f"line {node.lineno} may set {attribute} on an instance" if self._values.is_derived(target) else None


def _allows_unknown_attribute(node: ast.Call) -> bool:
    return (
        isinstance(node.func, ast.Name)
        or terminal_name(node.func) in {"__setattr__", "__delattr__"}
        or any(keyword.arg in {"raising", "create", None} for keyword in node.keywords)
    )


def _class_uses(tree: ast.Module, owner: _Owner) -> Iterator[str]:
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(name=owner.name, body=body):
                yield from _own_class_uses(body, owner)
            case ast.ClassDef(bases=bases) if owner.name in map(terminal_name, map(_unsubscripted, bases)):
                yield f"line {node.lineno} subclasses {owner.name}"
            case ast.alias(name=imported, asname=str() as alias) if imported.rpartition(".")[2] == owner.name != alias:
                yield f"imports {owner.name} as {alias}"
            case ast.Assign() | ast.AnnAssign() | ast.NamedExpr() if node.value and owner.is_named_by(node.value):
                yield f"line {node.lineno} gives {owner.name} another name"
            case ast.Attribute() | ast.Call():
                yield from _class_attribute_uses(node, owner)
            case _:
                pass


def _class_attribute_uses(node: ast.Attribute | ast.Call, owner: _Owner) -> Iterator[str]:
    match node:
        case ast.Attribute(value=value, attr=attr) if owner.is_named_by(value) and attr in owner.fields:
            yield f"line {node.lineno} reads or sets {owner.name}.{attr} on the class"
        case ast.Call(func=function, args=[target, *_]) if owner.is_named_by(target):
            if terminal_name(function) in {"getattr", "hasattr", "vars"}:
                yield f"line {node.lineno} looks up attributes of {owner.name}"
        case _:
            pass


def _own_class_uses(body: Iterable[ast.stmt], owner: _Owner) -> Iterator[str]:
    for node in (child for statement in body for child in walk_ast(statement)):
        match node:
            case ast.Name(id="__class__") | ast.Attribute(attr="__class__"):
                yield f"line {node.lineno} uses __class__, which slots=True replaces"
            case ast.Attribute(value=ast.Name(id="cls") | ast.Call(func=ast.Name(id="type")), attr=attr) if (
                attr in owner.fields
            ):
                yield f"line {node.lineno} reads the class attribute {attr}"
            case _:
                pass


def _carrier_names(tree: ast.Module, name: str) -> Iterator[str]:
    owner = {name}
    for node in walk_ast(tree):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if _may_return(node, owner):
                yield node.name
            case ast.AnnAssign(target=target, annotation=annotation) if refers_to(annotation, owner):
                yield from target_names([target])
            case ast.Assign(targets=targets, value=value) if refers_to(value, owner):
                yield from target_names(targets)
            case ast.TypeAlias(name=ast.Name(id=alias), value=value) if refers_to(value, owner):
                yield alias
            case _:
                pass


def _may_return(function: _Function, owner: AbstractSet[str]) -> bool:
    if function.name.startswith("test"):
        return False
    if function.returns is not None:
        return refers_to(function.returns, owner)
    return any(refers_to(statement, owner) for statement in function.body)


@lru_cache(maxsize=_CACHED_FILES)
def _reading_functions(raw: bytes) -> frozenset[str] | None:
    if (tree := _parse(raw)) is None:
        return None
    found: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(name=name, body=body) if any(map(_is_reading_function, body)):
                found.add(name)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if not name.startswith(("test_", "__")):
                if _is_reading_function(node):
                    found.add(name)
            case _:
                pass
    return frozenset(found)


def _is_reading_function(statement: ast.AST) -> bool:
    if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    given = {argument.arg for argument in parameters(statement.args)} - RECEIVERS
    return any(_reads_given(node, given) for node in walk_ast(statement))


def _reads_given(node: ast.AST, given: AbstractSet[str]) -> bool:
    match node:
        case ast.Attribute(attr=attr, value=receiver) if attr in _DICT_ATTRIBUTES:
            return expression_root(receiver) not in RECEIVERS
        case ast.Constant(value=str() as text):
            return text in _DICT_ATTRIBUTES
        case ast.Call(func=ast.Name(id=function), args=[target, *_]) if function in _BUILTIN_REFLECTION:
            return expression_root(target) in given
        case ast.Call(func=function, args=[_, *_]) if expression_root(function) in _STATE_MODULES:
            return True
        case ast.Call():
            return any(terminal_name(value) in _BUILTIN_REFLECTION for value in _arguments(node))
        case _:
            return False


def _weak_containers(tree: ast.Module, state: AbstractSet[str]) -> frozenset[str]:
    names: set[str] = set()
    if not state:
        return frozenset()
    for node in walk_ast(tree):
        match node:
            case ast.Assign(targets=targets, value=ast.Call(func=function)) if expression_root(function) in state:
                names.update(target_names(targets))
            case ast.AnnAssign(target=target, annotation=annotation) if refers_to(annotation, state):
                names.update(target_names([target]))
            case _:
                pass
    return frozenset(names)


def _state_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Import(names=aliases):
                names.update(
                    (alias.asname or alias.name).partition(".")[0] for alias in aliases if _keeps_state(alias.name)
                )
            case ast.ImportFrom(module=str() as module, level=0, names=aliases) if _keeps_state(module):
                names.update(alias.asname or alias.name for alias in aliases)
            case _:
                pass
    return frozenset(names)


def _keeps_state(module: str) -> bool:
    return module.partition(".")[0] in _STATE_MODULES


def _reflects(raw: bytes) -> bool:
    return any(token in raw for token in _REFLECTION)


def _parse(raw: bytes) -> ast.Module | None:
    try:
        return ast.parse(raw)
    except SyntaxError, ValueError:
        return None


def _unsubscripted(node: ast.expr) -> ast.expr:
    return node.value if isinstance(node, ast.Subscript) else node


def _texts(node: ast.Call) -> Iterator[str]:
    for value in node.args:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            yield value.value


def _arguments(node: ast.Call) -> tuple[ast.expr, ...]:
    return (*node.args, *(keyword.value for keyword in node.keywords))
