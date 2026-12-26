import ast
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final, final

from sarj_python_lint._repository_words import files_with_any_word
from sarj_python_lint._source import read_python_source
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._pytest_config import conftest_trees


if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PARAMETRIZE: Final = "parametrize"
_OWN_MARKS: Final = "pytestmark"
_ID_HOOK: Final = "pytest_make_parametrize_id"
_NAMED_READERS: Final = frozenset({"get_closest_marker", "iter_markers", "iter_markers_with_node"})
_WHOLE_READERS: Final = frozenset({"_idlist", "get_unpacked_marks", "own_markers"})
_READERS: Final = _NAMED_READERS | _WHOLE_READERS | {_OWN_MARKS}
_NAMES: Final = frozenset({"get_unpacked_marks", _ID_HOOK})
_BY_NAME: Final = frozenset({"attrgetter", "getattr", "getattr_static", "methodcaller"})
_WORDS: Final = (*sorted(_READERS - {_OWN_MARKS}), _ID_HOOK)


@final
class ParametrizeReaderFacts:
    def __init__(self) -> None:
        self._roots: dict[Path, bool] = {}

    def repository_reads_marks(self, context: PythonFileContext) -> bool:
        config = context.session.pytest_config.nearest(context.path)
        if any(tree is None or reads_parametrize_marks(tree) for tree in conftest_trees(context.path, config)):
            return True
        root = next((parent for parent in context.path.absolute().parents if (parent / ".git").exists()), None)
        if root is None:
            return False
        if root not in self._roots:
            self._roots[root] = _any_file_reads_marks(context)
        return self._roots[root]


def reads_parametrize_marks(tree: ast.AST) -> bool:
    calls = {id(node.func): node for node in walk_ast(tree) if isinstance(node, ast.Call)}
    return any(_reads(node, calls.get(id(node))) for node in walk_ast(tree))


def _any_file_reads_marks(context: PythonFileContext) -> bool:
    if context.tree is None or reads_parametrize_marks(context.tree):
        return True
    files = files_with_any_word(context.path, _WORDS)
    return files is None or any(map(_file_reads_marks, files))


def _file_reads_marks(path: Path) -> bool:
    if path.suffix != ".py":
        return False
    try:
        return reads_parametrize_marks(ast.parse(read_python_source(path)))
    except OSError, SyntaxError, ValueError, RecursionError:
        return True


def _reads(node: ast.AST, call: ast.Call | None) -> bool:
    match node:
        case ast.Attribute(attr=name, ctx=ast.Load()) if name in _READERS:
            return name not in _NAMED_READERS or call is None or _may_ask_for_parametrize(call)
        case ast.Name(id=name):
            return name in _NAMES
        case ast.alias(name=name, asname=renamed):
            return name in _NAMES or renamed in _NAMES
        case ast.Subscript(value=ast.Attribute(attr="keywords"), slice=key):
            return isinstance(key, ast.Constant) and key.value == _PARAMETRIZE
        case ast.MatchClass(kwd_attrs=names):
            return not _READERS.isdisjoint(names)
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return name == _ID_HOOK
        case ast.Call(func=ast.Attribute(value=ast.Attribute(attr="keywords"), attr="get"), args=[key, *_]):
            return isinstance(key, ast.Constant) and key.value == _PARAMETRIZE
        case ast.Call(func=function, args=arguments):
            return terminal_name(function) in _BY_NAME and not _READERS.isdisjoint(_texts(arguments))
        case _:
            return False


def _may_ask_for_parametrize(call: ast.Call) -> bool:
    asked = [*call.args[:1], *(keyword.value for keyword in call.keywords if keyword.arg in {"name", None})]
    match asked:
        case [ast.Constant(value=str() as name)]:
            return name == _PARAMETRIZE
        case _:
            return True


def _texts(arguments: Sequence[ast.expr]) -> Iterator[str]:
    for argument in arguments:
        if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
            yield from argument.value.split(".")
