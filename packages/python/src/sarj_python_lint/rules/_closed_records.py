import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._closed_helpers import dynamic_namespace


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_DATACLASS: Final = "dataclasses.dataclass"
_FIELD: Final = "dataclasses.field"
_NAMED_TUPLES: Final = frozenset({"typing.NamedTuple", "typing_extensions.NamedTuple"})
_CLASS_VARIABLES: Final = frozenset({"typing.ClassVar", "typing_extensions.ClassVar"})
_CONTAINERS: Final = frozenset(
    {
        "asyncio.Queue",
        "collections.defaultdict",
        "collections.deque",
        "contextvars.ContextVar",
        "dict",
        "frozenset",
        "list",
        "set",
        "tuple",
    }
)
_KEYWORDS_FOLLOW: Final = "dataclasses.KW_ONLY"
_QUOTED: Final = "a quoted annotation"
_UNREADABLE_KINDS: Final = frozenset({_QUOTED, "dataclasses.InitVar"})
_PLAIN_STATEMENTS: Final = (
    ast.AnnAssign,
    ast.Assign,
    ast.Expr,
    ast.Pass,
    ast.FunctionDef,
    ast.AsyncFunctionDef,
    ast.ClassDef,
)
_FINAL: Final = frozenset({"typing.final", "typing_extensions.final"})
_CONSTRUCTORS: Final = frozenset({"__init__", "__new__"})
_PLAIN_BASES: Final = frozenset(
    {"abc.ABC", "typing.Generic", "typing.Protocol", "typing_extensions.Protocol", *_NAMED_TUPLES}
)
_PLAIN_DECORATORS: Final = frozenset(
    {
        "abc.abstractmethod",
        "classmethod",
        "contextlib.asynccontextmanager",
        "contextlib.contextmanager",
        "functools.cached_property",
        "property",
        "pytest.fixture",
        "staticmethod",
        "typing.overload",
        "typing.override",
        "typing_extensions.override",
        _DATACLASS,
        *_FINAL,
    }
)
_READS_OR_BUILDS_FROM_DATA: Final = frozenset(
    {
        "dataclasses.fields",
        "pydantic.RootModel",
        "pydantic.TypeAdapter",
        "pydantic.create_model",
        "pydantic.validate_call",
    }
)
_CLASS_CHECKS: Final = frozenset({"isinstance", "issubclass", "cast"})


@dataclass(frozen=True, slots=True, kw_only=True)
class _Settings:
    is_parameter: bool = True
    keyword_only: bool | None = None
    default: ast.expr | None = None


def record_constructor(record: ast.ClassDef, context: PythonFileContext) -> ast.FunctionDef | None:
    if (
        not record.name.startswith("_")
        or record.name.startswith("__")
        or record.keywords
        or any(isinstance(item, ast.FunctionDef) and item.name in _CONSTRUCTORS for item in record.body)
    ):
        return None
    kw_only = _generated_keyword_only(record, context)
    arguments = None if kw_only is None else _arguments(record, context, kw_only=kw_only)
    if arguments is None:
        return None
    return ast.FunctionDef(name=record.name, args=arguments, body=record.body, lineno=record.lineno, col_offset=0)


def record_references(
    record: ast.ClassDef, options: frozenset[str], context: PythonFileContext
) -> list[ast.Name] | None:
    if (
        context.resource_provenance.bindings.get(context.tree, {}).get(record.name) != (record,)
        or dynamic_namespace(context)
        or _constructs_without_the_name(record, context)
        or _reads_a_default(record, options)
    ):
        return None
    return _constructing_uses(record.name, context, frozenset())


def _generated_keyword_only(record: ast.ClassDef, context: PythonFileContext) -> bool | None:
    decorators = [item for item in record.decorator_list if _qualified(item, context) not in _FINAL]
    match record.bases, decorators:
        case [base], [] if _qualified(base, context) in _NAMED_TUPLES:
            return False
        case [], [ast.Call(func=decorator, args=[], keywords=keywords)] if _qualified(decorator, context) == _DATACLASS:
            settings = _settings(keywords)
            return bool(settings.keyword_only) if settings is not None and settings.is_parameter else None
        case [], [decorator] if _qualified(decorator, context) == _DATACLASS:
            return False
        case _:
            return None


def _arguments(record: ast.ClassDef, context: PythonFileContext, *, kw_only: bool) -> ast.arguments | None:
    if any(not isinstance(item, _PLAIN_STATEMENTS) for item in record.body):
        return None
    arguments = ast.arguments(posonlyargs=[], args=[], defaults=[], kwonlyargs=[], kw_defaults=[])
    for item in record.body:
        if not isinstance(item, ast.AnnAssign) or not isinstance(item.target, ast.Name):
            continue
        kind = _kind(item.annotation, context)
        if kind == _KEYWORDS_FOLLOW:
            kw_only = True
        elif kind in _UNREADABLE_KINDS or (settings := _field_settings(item, context)) is None:
            return None
        elif settings.is_parameter and kind not in _CLASS_VARIABLES:
            is_keyword_only = kw_only if settings.keyword_only is None else settings.keyword_only
            _add_parameter(
                arguments, _parameter(item.target, item.annotation), settings.default, keyword_only=is_keyword_only
            )
    return arguments


def _kind(annotation: ast.expr, context: PythonFileContext) -> str | None:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        return _QUOTED
    return _qualified(annotation.value if isinstance(annotation, ast.Subscript) else annotation, context)


def _parameter(target: ast.Name, annotation: ast.expr) -> ast.arg:
    return ast.arg(
        arg=target.id,
        annotation=annotation,
        lineno=target.lineno,
        col_offset=target.col_offset,
        end_lineno=annotation.end_lineno,
        end_col_offset=annotation.end_col_offset,
    )


def _add_parameter(
    arguments: ast.arguments, parameter: ast.arg, default: ast.expr | None, *, keyword_only: bool
) -> None:
    if keyword_only:
        arguments.kwonlyargs.append(parameter)
        arguments.kw_defaults.append(default)
        return
    arguments.args.append(parameter)
    if default is not None:
        arguments.defaults.append(default)


def _field_settings(item: ast.AnnAssign, context: PythonFileContext) -> _Settings | None:
    match item.value:
        case ast.Call(func=function, keywords=keywords) if _qualified(function, context) == _FIELD:
            return _settings(keywords, item.value)
        case value:
            return _Settings(default=value)


def _settings(keywords: Sequence[ast.keyword], field: ast.expr | None = None) -> _Settings | None:
    named = {keyword.arg: keyword.value for keyword in keywords}
    if None in named:
        return None
    default = field if "default" in named or "default_factory" in named else None
    match named.get("init"), named.get("kw_only"):
        case (None | ast.Constant() as init, None | ast.Constant() as keyword_only):
            return _Settings(
                is_parameter=init is None or bool(init.value),
                keyword_only=None if keyword_only is None else bool(keyword_only.value),
                default=default,
            )
        case _:
            return None


def _constructs_without_the_name(record: ast.ClassDef, context: PythonFileContext) -> bool:
    class_names = {"cls", "__class__"}
    for method in record.body:
        if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) and method.decorator_list:
            class_names.update(item.arg for item in (*method.args.posonlyargs, *method.args.args)[:1])
    class_names.discard("self")
    return (
        any(isinstance(node, ast.Name) and node.id in class_names for node in walk_ast(record))
        or any(node.attr in {"__class__", record.name} for node in context.nodes(ast.Attribute))
        or any(
            _qualified(node, context) in _READS_OR_BUILDS_FROM_DATA for node in context.nodes(ast.Name, ast.Attribute)
        )
        or any(
            isinstance(node.func, ast.Name) and node.func.id == "type" and _is_used_as_a_class(node, context)
            for node in context.nodes(ast.Call)
        )
    )


def _is_used_as_a_class(node: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(node):
        case ast.Attribute(attr="__name__" | "__qualname__") | ast.Compare():
            return False
        case _:
            return True


def _reads_a_default(record: ast.ClassDef, options: frozenset[str]) -> bool:
    return any(
        isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in options
        for item in record.body
        for part in _evaluated_with_the_class(item)
        for node in walk_ast(part)
    )


def _evaluated_with_the_class(item: ast.stmt) -> Sequence[ast.AST]:
    match item:
        case (
            ast.FunctionDef(args=arguments, decorator_list=decorators)
            | ast.AsyncFunctionDef(args=arguments, decorator_list=decorators)
        ):
            return [arguments, *decorators]
        case _:
            return [item]


def _constructing_uses(name: str, context: PythonFileContext, aliases: frozenset[str]) -> list[ast.Name] | None:
    uses: list[ast.Name] = []
    for reference in context.nodes(ast.Name):
        if reference.id != name or isinstance(reference.ctx, ast.Store):
            continue
        if alias := _alias_of(reference, context):
            if alias not in aliases and (
                not alias.startswith("_") or _constructing_uses(alias, context, aliases | {name, alias}) != []
            ):
                return None
        elif not _only_names_the_type(reference, context):
            uses.append(reference)
    return uses


def _alias_of(reference: ast.Name, context: PythonFileContext) -> str | None:
    whole = _whole_type(reference, context)
    match context.parents.get(whole):
        case ast.TypeAlias(name=ast.Name(id=alias)) as statement if statement.value is whole:
            return alias
        case ast.Assign(targets=[ast.Name(id=alias)]) if isinstance(whole, ast.BinOp | ast.Subscript):
            return alias
        case _:
            return None


def _whole_type(reference: ast.expr, context: PythonFileContext) -> ast.expr:
    current = reference
    while True:
        match context.parents.get(current):
            case ast.Subscript(slice=part) as parent if part is current:
                current = parent
            case ast.BinOp() | ast.Tuple() | ast.List() as parent:
                current = parent
            case _:
                return current


def _only_names_the_type(reference: ast.Name, context: PythonFileContext) -> bool:
    whole = _whole_type(reference, context)
    parent = context.parents.get(whole)
    match parent:
        case ast.MatchClass() | ast.Compare():
            return True
        case ast.Call(func=ast.Name(id=check)) if check in _CLASS_CHECKS:
            return True
        case ast.Call(func=function) if function is whole:
            return _is_container(whole, context)
        case ast.keyword(arg="default_factory"):
            return _is_container(whole, context)
        case ast.AnnAssign(annotation=annotation) if annotation is whole:
            owner = context.parents.get(parent)
            return not isinstance(owner, ast.ClassDef) or _is_plain(owner, context)
        case ast.arg():
            return _is_plain(context.parents.get(context.parents.get(parent, parent)), context)
        case ast.FunctionDef(returns=returns) | ast.AsyncFunctionDef(returns=returns) if returns is whole:
            return _is_plain(parent, context)
        case _:
            return False


def _is_container(whole: ast.expr, context: PythonFileContext) -> bool:
    if not isinstance(whole, ast.Subscript):
        return False
    head = whole.value
    return (
        head.id if isinstance(head, ast.Name) and head.id in _CONTAINERS else _qualified(head, context)
    ) in _CONTAINERS


def _is_plain(owner: ast.AST | None, context: PythonFileContext) -> bool:
    match owner:
        case ast.ClassDef(bases=bases, decorator_list=decorators):
            return all(_known(bases, _PLAIN_BASES, context)) and all(_known(decorators, _PLAIN_DECORATORS, context))
        case ast.FunctionDef(decorator_list=decorators) | ast.AsyncFunctionDef(decorator_list=decorators):
            return all(_known(decorators, _PLAIN_DECORATORS, context))
        case _:
            return True


def _known(nodes: Sequence[ast.expr], names: frozenset[str], context: PythonFileContext) -> Iterator[bool]:
    for node in nodes:
        yield _qualified(node.value if isinstance(node, ast.Subscript) else node, context) in names


def _qualified(node: ast.expr, context: PythonFileContext) -> str | None:
    target = node.func if isinstance(node, ast.Call) else node
    if isinstance(target, ast.Name) and target.id in _PLAIN_DECORATORS:
        return target.id
    return context.module_imports.resolved_qualified_name(target)
