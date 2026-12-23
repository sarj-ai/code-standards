import ast
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._model_scope import (
    SPREAD,
    config_entries,
    module_config_constants,
    mutates_itself,
    pydantic_models,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator

    from sarj_python_lint._file_context import PythonFileContext


_CACHE_DECORATORS: Final = frozenset({"functools.cache", "functools.lru_cache", "async_lru.alru_cache"})
_DATACLASS: Final = "dataclasses.dataclass"
_MUTABLE_BUILTINS: Final = frozenset({"bytearray", "dict", "list", "set"})
_MUTABLE_IMPORTED: Final = frozenset(
    {
        "collections.Counter",
        "collections.OrderedDict",
        "collections.defaultdict",
        "collections.deque",
        "typing.Counter",
        "typing.DefaultDict",
        "typing.Deque",
        "typing.Dict",
        "typing.List",
        "typing.OrderedDict",
        "typing.Set",
    }
)
_MUTATING_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "clear",
        "discard",
        "extend",
        "insert",
        "pop",
        "popitem",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "update",
    }
)

_MATCH = """\
from pydantic import BaseModel


class Profile(BaseModel):
    id: str
    terms: list[str]


class ProfileStore:
    def __init__(self) -> None:
        self._cache: dict[str, Profile] = {}

    def get(self, profile_id: str) -> Profile:
        if profile_id in self._cache:
            return self._cache[profile_id]
        profile = Profile(id=profile_id, terms=[])
        self._cache[profile_id] = profile
        return profile
"""

_NO_MATCH = (
    _MATCH.replace(
        "class Profile(BaseModel):\n",
        'class Profile(BaseModel):\n    model_config = ConfigDict(frozen=True, extra="forbid")\n\n',
    )
    .replace("import BaseModel", "import BaseModel, ConfigDict")
    .replace("list[str]", "tuple[str, ...]")
    .replace("terms=[]", "terms=()")
)


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


class _Scoped(NamedTuple):
    node: ast.AST
    owner: ast.ClassDef | None


class _Method(NamedTuple):
    function: _Function
    owner: ast.ClassDef | None


class _Owner(NamedTuple):
    owner: str
    value: str


class _Site(NamedTuple):
    anchor: ast.stmt
    key: _Owner
    subject: str


@final
class NoMutableSharedCacheValue(Rule):
    id = "no-mutable-shared-cache-value"
    code = "SARJ628"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not hand every caller the same mutable object from a cache.",
        rationale=(
            "A `functools.cache` or `async_lru.alru_cache` function, or a method that stores its result in an "
            "instance cache and returns it, gives every caller the same object. When that object is a "
            "`list`/`dict`/`set` or a non-frozen Pydantic model or dataclass, one caller's in-place change silently "
            "rewrites what every later caller reads, and the cache no longer matches its source."
        ),
        remediation=(
            "Freeze the cached record (`model_config = ConfigDict(frozen=True, ...)` or "
            "`@dataclass(frozen=True)`) and give its collection fields `tuple`/`frozenset`/`Mapping` types, or "
            "annotate the cached function's result as `tuple[T, ...]`, `frozenset[T]` or `Mapping[K, V]`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Cached functions are those decorated with `functools.cache`, `functools.lru_cache` or "
                "`async_lru.alru_cache`; their declared return type (without `None`) is checked. Instance caches "
                "are methods that assign `self.<attribute>[key]` and return the assigned name or that same entry; "
                "`setdefault` is skipped, because it usually hands out a collection to fill."
            ),
            (
                "Records are module-level Pydantic models or plain dataclasses declared in the same file. A record "
                "whose `frozen` setting is declared (even `False`) or comes from a shared config object, that "
                "mutates itself, or whose field names are written, deleted or mutated anywhere in the file is skipped."
            ),
            (
                "A method that assigns `<receiver>.<attribute> = alru_cache(...)(<receiver>.<method>)` (or another "
                "cache function called the same way) is checked against the declared result of that method when it "
                "is defined in the same class. Other cached callables assigned to an attribute (a framework callback "
                "such as `app.openapi`) are skipped."
            ),
            "Tests, test support and generated files are skipped. One diagnostic per cache owner and value type.",
        ),
        examples={
            "cached-mutable-model": RuleExample(
                title="A store caches a mutable model and returns the shared instance",
                outcome=ExampleOutcome.MATCH,
                files={"app/profiles.py": _MATCH},
                focus_path="app/profiles.py",
                expected_count=1,
                public=True,
            ),
            "cached-frozen-model": RuleExample(
                title="A store caches a frozen model with tuple fields",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/profiles.py": _NO_MATCH},
                focus_path="app/profiles.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or _skipped(context):
            return []
        records = _mutable_records(context, tree)
        callbacks = _attribute_assigned_names(tree)
        wrappers = "cache" in context.source
        findings: list[Diagnostic] = []
        seen: set[_Owner] = set()
        for method in sorted(_functions(tree), key=lambda item: item.function.lineno):
            for anchor, key, subject in _cache_sites(context, method, records, callbacks, wrappers=wrappers):
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    Diagnostic(
                        context.path,
                        anchor.lineno,
                        anchor.col_offset + 1,
                        self.code,
                        f"{subject}; an in-place change by one caller rewrites what every later caller reads. "
                        "Freeze the value or return a read-only type (tuple, frozenset, Mapping).",
                        severity=Severity.ERROR,
                    )
                )
        return findings


def _cache_sites(
    context: PythonFileContext,
    method: _Method,
    records: frozenset[str],
    callbacks: Collection[str],
    *,
    wrappers: bool,
) -> Iterator[_Site]:
    function, owner = method
    if wrappers and owner is not None:
        yield from _wrapped_methods(context, function, owner, records)
    if function.returns is None or (value := _value_type(context, function.returns, records)) is None:
        return
    if _is_cached(context, function):
        if function.name not in callbacks:
            subject = f"`{function.name}` is cached, so every caller shares the same `{value}`"
            yield _Site(function, _Owner(owner.name if owner else function.name, value), subject)
    elif owner is not None and (store := _instance_cache_store(function)) is not None:
        subject = f"`{owner.name}.{function.name}` caches and returns one shared `{value}`"
        yield _Site(store, _Owner(owner.name, value), subject)


def _wrapped_methods(
    context: PythonFileContext, function: _Function, owner: ast.ClassDef, records: frozenset[str]
) -> Iterator[_Site]:
    match [*function.args.posonlyargs, *function.args.args]:
        case [ast.arg(arg=receiver), *_]:
            pass
        case _:
            return
    for node in walk_ast(function):
        match node:
            case (
                ast.Assign(targets=[ast.Attribute(value=ast.Name(id=target), attr=attribute)], value=value)
                | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=target), attr=attribute), value=value)
            ) if target == receiver:
                pass
            case _:
                continue
        match value:
            case ast.Call(func=wrapper, args=[ast.Attribute(value=ast.Name(id=wrapped_receiver), attr=name)]) if (
                wrapped_receiver == receiver
                and context.module_imports.resolved_qualified_name(_decorator_target(wrapper)) in _CACHE_DECORATORS
                and (wrapped := _method(owner, name)) is not None
                and wrapped.returns is not None
                and (cached := _value_type(context, wrapped.returns, records)) is not None
            ):
                subject = f"`{owner.name}.{attribute}` caches `{owner.name}.{name}`, so every caller shares the same `{cached}`"
                yield _Site(node, _Owner(owner.name, cached), subject)
            case _:
                continue


def _method(owner: ast.ClassDef, name: str) -> _Function | None:
    return next(
        (
            statement
            for statement in owner.body
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name == name
        ),
        None,
    )


def _skipped(context: PythonFileContext) -> bool:
    return (
        context.generated
        or is_test_path(context.path)
        or is_test_support_path(context.path)
        or ("cache" not in context.source and "self." not in context.source)
    )


def _functions(tree: ast.Module) -> Iterator[_Method]:
    pending = [_Scoped(tree, None)]
    while pending:
        node, owner = pending.pop()
        for child in child_nodes(node):
            match child:
                case ast.ClassDef():
                    pending.append(_Scoped(child, child))
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    yield _Method(child, owner)
                    pending.append(_Scoped(child, None))
                case _:
                    pending.append(_Scoped(child, owner))


def _is_cached(context: PythonFileContext, function: _Function) -> bool:
    return any(
        context.module_imports.resolved_qualified_name(_decorator_target(decorator)) in _CACHE_DECORATORS
        for decorator in function.decorator_list
    )


def _decorator_target(decorator: ast.expr) -> ast.expr:
    match decorator:
        case ast.Call(func=target):
            return target
        case _:
            return decorator


def _instance_cache_store(function: _Function) -> ast.Assign | None:
    returned = {
        ast.unparse(node.value)
        for node in walk_ast(function)
        if isinstance(node, ast.Return) and isinstance(node.value, ast.Name | ast.Subscript)
    }
    for node in walk_ast(function):
        match node:
            case ast.Assign(targets=targets, value=value) if any(_is_instance_entry(target) for target in targets):
                pass
            case _:
                continue
        held = (item for item in (*targets, value) if isinstance(item, ast.Name | ast.Subscript))
        if not returned.isdisjoint(map(ast.unparse, held)):
            return node
    return None


def _is_instance_entry(target: ast.expr) -> bool:
    match target:
        case ast.Subscript(value=ast.Attribute(value=ast.Name(id="self")), slice=key):
            return not isinstance(key, ast.Slice)
        case _:
            return False


def _value_type(context: PythonFileContext, annotation: ast.expr, records: frozenset[str]) -> str | None:
    match [member for member in _union_members(annotation) if not is_none(member)]:
        case [ast.Subscript(value=base) | base]:
            pass
        case _:
            return None
    match base:
        case ast.Name(id=name) if name in records or (
            name in _MUTABLE_BUILTINS and context.module_imports.builtin_is_unshadowed(name)
        ):
            return name
        case _:
            qualified = context.module_imports.resolved_qualified_name(base)
            return qualified.rpartition(".")[2] if qualified in _MUTABLE_IMPORTED else None


def _union_members(annotation: ast.expr) -> Iterator[ast.expr]:
    match annotation:
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            yield from _union_members(left)
            yield from _union_members(right)
        case ast.Constant(value=str() as text):
            try:
                parsed = ast.parse(text, mode="eval").body
            except SyntaxError:
                return
            yield from _union_members(parsed)
        case _:
            yield annotation


def _mutable_records(context: PythonFileContext, tree: ast.Module) -> frozenset[str]:
    models = pydantic_models(context)
    module_configs = module_config_constants(tree)
    candidates: dict[str, ast.ClassDef] = {
        name: model.node
        for name, model in models.items()
        if not model.settings
        and {"frozen", SPREAD}.isdisjoint(config_entries(model.node, models, module_configs=module_configs))
    }
    for node in tree.body:
        match node:
            case ast.ClassDef(bases=[], name=name) if _is_unfrozen_dataclass(context, node):
                candidates[name] = node
            case _:
                continue
    if not candidates:
        return frozenset()
    written = _written_attributes(tree)
    return frozenset(
        name for name, node in candidates.items() if not mutates_itself(node) and written.isdisjoint(_field_names(node))
    )


def _is_unfrozen_dataclass(context: PythonFileContext, node: ast.ClassDef) -> bool:
    for decorator in node.decorator_list:
        if context.module_imports.resolved_qualified_name(_decorator_target(decorator)) != _DATACLASS:
            continue
        match decorator:
            case ast.Call(keywords=keywords):
                return all(keyword.arg != "frozen" for keyword in keywords)
            case _:
                return True
    return False


def _field_names(node: ast.ClassDef) -> set[str]:
    return {
        statement.target.id
        for statement in node.body
        if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
    }


def _written_attributes(tree: ast.Module) -> set[str]:
    written: set[str] = set()
    for node in walk_ast(tree):
        match node:
            case ast.Attribute(value=receiver, attr=name, ctx=ast.Store() | ast.Del()) if not (
                isinstance(receiver, ast.Name) and receiver.id in {"self", "cls"}
            ):
                written.add(name)
            case ast.Subscript(value=ast.Attribute(attr=name), ctx=ast.Store() | ast.Del()):
                written.add(name)
            case ast.Call(func=ast.Attribute(value=ast.Attribute(attr=name), attr=method)) if (
                method in _MUTATING_METHODS
            ):
                written.add(name)
            case _:
                continue
    return written


def _attribute_assigned_names(tree: ast.Module) -> set[str]:
    return {
        node.value.id
        for node in walk_ast(tree)
        if isinstance(node, ast.Assign)
        and isinstance(node.value, ast.Name)
        and any(isinstance(target, ast.Attribute) for target in node.targets)
    }
