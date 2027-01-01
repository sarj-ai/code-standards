import ast
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from sarj_python_lint._repository_words import files_with_any_word, module_file
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics
from sarj_python_lint.rules._ast_index import has_own_yield, nodes, own_scope, walk as walk_ast
from sarj_python_lint.rules._ast_names import enclosing_scope, is_none, self_field, unqualified_name
from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._private_default_edits import names_reached


if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._private_default_edits import Function


_NO_RESULT: Final = frozenset({"Never", "NoReturn"})
_METHOD_DECORATORS: Final = frozenset({"staticmethod", "classmethod"})
_PLAIN_BASES: Final = frozenset({"ABC", "Generic", "Protocol", "object"})
_MAX_DEPTH: Final = 16


@dataclass(frozen=True, slots=True)
class _Module:
    path: Path
    tree: ast.Module


def unread_results(context: PythonFileContext, is_explained: Callable[[ast.Expr], bool]) -> list[Function]:
    if is_test_path(context.path) or is_test_support_path(context.path):
        return []
    dropped = {
        call.func: statement
        for statement in context.nodes(ast.Expr)
        if isinstance(call := awaited(statement.value), ast.Call)
    }
    names = frozenset(map(unqualified_name, dropped))
    candidates = [
        function
        for function in private_functions(context)
        if function.name in names and returns_a_value(function, context)
    ]
    if not candidates or dynamic_namespace(context):
        return []
    references = references_to(context, frozenset(function.name for function in candidates))
    return without_other_uses(
        [
            function
            for function in candidates
            if _drops_every_result(function, references[function.name], dropped, context)
            and not any(is_explained(dropped[reference]) for reference in references[function.name])
        ],
        context,
    )


def awaited(value: ast.expr | None) -> ast.expr | None:
    return value.value if isinstance(value, ast.Await) else value


def private_functions(context: PythonFileContext) -> list[Function]:
    functions = context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
    definitions = Counter(function.name for function in functions)
    return [function for function in functions if definitions[function.name] == 1 and _is_private(function, context)]


def _is_private(function: Function, context: PythonFileContext) -> bool:
    if function.name.startswith("__") or function.name.endswith("_"):
        return False
    decorators = [unqualified_name(decorator) for decorator in function.decorator_list]
    match context.parents.get(function):
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            return not decorators
        case ast.Module():
            return function.name.startswith("_") and not decorators
        case ast.ClassDef(bases=bases):
            return (
                function.name.startswith("_")
                and _METHOD_DECORATORS.issuperset(decorators)
                and all(unqualified_name(_origin(base)) != "Protocol" for base in bases)
            )
        case _:
            return False


def _origin(base: ast.expr) -> ast.expr:
    return base.value if isinstance(base, ast.Subscript) else base


def returns_a_value(function: Function, context: PythonFileContext) -> bool:
    returns = AnnotationSemantics.parse(function.returns)
    return (
        returns is not None
        and not is_none(returns)
        and unqualified_name(returns) not in _NO_RESULT
        and not any(
            isinstance(node, ast.Name) and node.id in context.type_parameter_names for node in walk_ast(returns)
        )
        and any(
            isinstance(node, ast.Return) and node.value is not None and not is_none(node.value)
            for node in own_scope(function)
        )
        and not has_own_yield(function)
    )


def references_to(context: PythonFileContext, names: frozenset[str]) -> Mapping[str, Sequence[ast.expr]]:
    references: defaultdict[str, list[ast.expr]] = defaultdict(list)
    for node in context.nodes(ast.Name, ast.Attribute):
        if (name := unqualified_name(node)) in names:
            references[name].append(node)
    return references


def _drops_every_result(
    function: Function,
    references: Sequence[ast.expr],
    dropped: Mapping[ast.expr, ast.Expr],
    context: PythonFileContext,
) -> bool:
    inside = range(function.lineno, (function.end_lineno or function.lineno) + 1)
    return any(reference.lineno not in inside for reference in references) and all(
        reference in dropped and call_result(reference, function, context) is not None for reference in references
    )


def call_result(reference: ast.expr, function: Function, context: PythonFileContext) -> ast.expr | None:
    call = context.parents.get(reference)
    if not isinstance(call, ast.Call) or call.func is not reference:
        return None
    parent = context.parents.get(call)
    awaited = parent if isinstance(parent, ast.Await) else None
    if (awaited is not None) != isinstance(function, ast.AsyncFunctionDef):
        return None
    owner = context.parents.get(function)
    if isinstance(owner, ast.ClassDef):
        is_direct = (
            self_field(reference) == function.name
            and enclosing_scope(context.parents, reference, (ast.ClassDef,)) is owner
        )
    else:
        is_direct = (
            isinstance(reference, ast.Name) and context.resource_provenance.binding(reference.id, reference) is function
        )
    return (awaited or call) if is_direct else None


def without_other_uses(functions: Sequence[Function], context: PythonFileContext) -> list[Function]:
    if context.tree is None:
        return []
    module = _Module(context.path, context.tree)
    owners = {context.parents.get(function) for function in functions}
    unknown = {
        owner for owner in owners if isinstance(owner, ast.ClassDef) and not _has_known_bases(owner, module, context)
    }
    named = names_reached(context.tree, frozenset(function.name for function in functions), attributes_are_known=True)
    found = [
        function
        for function in functions
        if context.parents.get(function) not in unknown and function.name not in named
    ]
    reachable = frozenset(function.name for function in found if not _is_nested(function, context))
    used = _names_used_elsewhere(reachable, context)
    return [function for function in found if function.name not in used]


def _has_known_bases(owner: ast.ClassDef, module: _Module, context: PythonFileContext, depth: int = 0) -> bool:
    return all(_is_known_base(_origin(base), module, context, depth) for base in owner.bases)


def _is_known_base(base: ast.expr, module: _Module, context: PythonFileContext, depth: int) -> bool:
    if (name := unqualified_name(base)) in _PLAIN_BASES:
        return True
    if not isinstance(base, ast.Name) or depth == _MAX_DEPTH:
        return False
    match [node for node in nodes(module.tree, ast.ClassDef, ast.alias, ast.Name) if _bound_name(node) == name]:
        case [ast.ClassDef() as declaration]:
            return _has_known_bases(declaration, module, context, depth + 1)
        case [ast.alias() as alias]:
            provider = _provider(alias, module, context)
            return provider is not None and _is_known_base(ast.Name(alias.name), provider, context, depth + 1)
        case _:
            return False


def _bound_name(node: ast.ClassDef | ast.alias | ast.Name) -> str | None:
    match node:
        case ast.ClassDef(name=name) | ast.alias(asname=str(name)) | ast.alias(name=name):
            return name
        case ast.Name(id=name, ctx=ast.Store()):
            return name
        case _:
            return None


def _provider(alias: ast.alias, module: _Module, context: PythonFileContext) -> _Module | None:
    sources = context.session.local_source
    for statement in nodes(module.tree, ast.ImportFrom):
        if alias in statement.names:
            path = sources.resolve_module(
                module.path, statement.module, statement.level, facts=context.session.first_party
            )
            if path is None and statement.module is not None and not statement.level:
                path = module_file(module.path, statement.module)
            source = None if path is None else sources.read_module(path)
            return None if source is None else _Module(source.path, source.tree)
    return None


def _is_nested(function: Function, context: PythonFileContext) -> bool:
    return isinstance(context.parents.get(function), ast.FunctionDef | ast.AsyncFunctionDef)


def _names_used_elsewhere(names: frozenset[str], context: PythonFileContext) -> frozenset[str]:
    if not names:
        return names
    files = files_with_any_word(context.path, sorted(names))
    return names if files is None else frozenset[str]().union(*(_names_used_in(path, names) for path in files))


def _names_used_in(path: Path, names: frozenset[str]) -> frozenset[str]:
    try:
        if path.suffix != ".py":
            text = path.read_text(encoding="utf-8", errors="replace")
            return frozenset(name for name in names if name in text)
        tree = ast.parse(read_python_source(path))
    except OSError, SyntaxError, ValueError, RecursionError:
        return names
    return names_reached(tree, names).union(*(names & _declared_names(item) for item in nodes(tree, ast.ClassDef)))


def _declared_names(declaration: ast.ClassDef) -> frozenset[str]:
    return frozenset(
        node.id if isinstance(node, ast.Name) else node.name
        for node in walk_ast(declaration)
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Name)
    )
