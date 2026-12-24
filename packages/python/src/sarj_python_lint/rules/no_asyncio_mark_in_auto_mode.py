import ast
from io import StringIO
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_MARK: Final = "pytest.mark.asyncio"
_MARK_READERS: Final = frozenset({"get_closest_marker", "iter_markers", "iter_markers_with_node"})
_MARK_COLLECTIONS: Final = frozenset({"keywords", "own_markers"})
_PATH: Final = "tests/test_reply.py"
_AUTO: Final = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
_MARKED: Final = """\
import pytest

from app.reply import reply


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["Sara", "Omar"])
async def test_reply(name: str) -> None:
    assert await reply(name) == f"Hello {name}"
"""
_UNMARKED: Final = _MARKED.replace("@pytest.mark.asyncio\n", "")
_CONFTEST: Final = """\
import pytest


def pytest_generate_tests(metafunc: pytest.Metafunc) -> None:
    if metafunc.definition.get_closest_marker("asyncio") is None:
        metafunc.fixturenames.append("real_clock")
"""


@final
class NoAsyncioMarkInAutoMode(Rule):
    id = "no-asyncio-mark-in-auto-mode"
    code = "SARJ805"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Leave out `@pytest.mark.asyncio` where pytest-asyncio already runs every async test.",
        rationale=(
            'With `asyncio_mode = "auto"`, pytest-asyncio adds the mark to every async test itself. Writing it as '
            "well tells the reader nothing, and the next test copies it."
        ),
        remediation=(
            "Delete the decorator, and `import pytest` when nothing else uses it. Keep a mark that has arguments, "
            "such as `loop_scope`."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reads the nearest pytest configuration above the test, as pytest does when it is started for that "
                "test. A `-c` or `--asyncio-mode` option on the command line, and an option in `addopts` that names "
                "asyncio, can choose another mode; only the last one is seen."
            ),
            (
                "Reports nothing when the test module or a `conftest.py` between it and the configuration reads marks, "
                "or adds an asyncio mark that the decorator would win over. Plugins are not read."
            ),
            (
                "Reports nothing when `pytestmark` or a decorator of an enclosing class is an asyncio mark with "
                "arguments, which the bare decorator overrides, or is not written as `pytest.mark.<name>`, or when an "
                "enclosing class has base classes. The same holds for a file with a star import or another asyncio "
                "mark with arguments, and for a test with an imported decorator that is not called. "
                "An imported mark that reaches the test through an alias, a call or `pytest.param` is not seen."
            ),
            (
                "Safe autofix deletes the decorator line. It is withheld when a comment is on that line or next to it, "
                "and it leaves an unused `import pytest` to Ruff F401."
            ),
        ),
        examples={
            "auto-mode": RuleExample(
                title="Auto mode already marks the test",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _AUTO, _PATH: _MARKED},
                fixed_files={"pyproject.toml": _AUTO, _PATH: _UNMARKED},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "strict-mode": RuleExample(
                title="Strict mode needs the mark",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _AUTO.replace("auto", "strict"), _PATH: _MARKED},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "conftest-reads-mark": RuleExample(
                title="A conftest.py reads the mark",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _AUTO, "tests/conftest.py": _CONFTEST, _PATH: _MARKED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "asyncio" not in context.symbol_source
            or not is_test_path(context.path)
            or context.generated
            or context.tree is None
        ):
            return []
        marks = [mark for test in collected_tests(context.tree.body) if (mark := _redundant_mark(test, context))]
        if not marks or not _module_marks_are_plain(context) or not _runs_in_auto_mode(context, context.tree):
            return []
        comments = comment_line_numbers(context.source)
        return [
            Diagnostic(
                path=context.path,
                line=mark.lineno,
                col=mark.col_offset + 1,
                code=self.code,
                message=(
                    '`asyncio_mode = "auto"` already runs this test with pytest-asyncio; delete `@pytest.mark.asyncio`'
                ),
                severity=Severity.WARNING,
                fixes=_build_fix(mark, context, comments),
            )
            for mark in marks
        ]


def _redundant_mark(test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> ast.expr | None:
    if not isinstance(test, ast.AsyncFunctionDef):
        return None
    owner = context.parents.get(test)
    while isinstance(owner, ast.ClassDef):
        if owner.bases or not all(_is_plain_mark(decorator, context) for decorator in owner.decorator_list):
            return None
        owner = context.parents.get(owner)
    if any(_may_be_imported_mark(decorator, context) for decorator in test.decorator_list):
        return None
    match [decorator for decorator in test.decorator_list if _is_asyncio_mark(decorator, context)]:
        case [ast.Call(args=[], keywords=[]) | ast.Attribute() | ast.Name() as mark]:
            return mark
        case _:
            return None


def _is_asyncio_mark(node: ast.expr, context: PythonFileContext) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return context.imports.resolved_qualified_name(target) == _MARK


def _may_be_imported_mark(decorator: ast.expr, context: PythonFileContext) -> bool:
    name = None if isinstance(decorator, ast.Call) else context.imports.resolved_qualified_name(decorator)
    return name is not None and not name.startswith("pytest.")


def _module_marks_are_plain(context: PythonFileContext) -> bool:
    if context.has_wildcard_import or _has_scoped_mark(context):
        return False
    if "pytestmark" not in context.symbol_source:
        return True
    if "pytestmark" in context.imports.bindings or any(
        node.attr == "pytestmark" for node in context.nodes(ast.Attribute)
    ):
        return False
    for name in context.nodes(ast.Name):
        if name.id != "pytestmark":
            continue
        match context.parents.get(name):
            case (
                ast.Assign(value=ast.List(elts=marks) | ast.Tuple(elts=marks))
                | ast.AnnAssign(value=ast.List(elts=marks) | ast.Tuple(elts=marks))
            ):
                pass
            case ast.Assign(value=mark) | ast.AnnAssign(value=ast.expr() as mark):
                marks = [mark]
            case _:
                return False
        if not all(_is_plain_mark(mark, context) for mark in marks):
            return False
    return True


def _has_scoped_mark(context: PythonFileContext) -> bool:
    return any(
        _is_asyncio_mark(call, context)
        and not _is_plain_mark(call, context)
        and not isinstance(context.parents.get(call), ast.FunctionDef | ast.AsyncFunctionDef)
        for call in context.nodes(ast.Call)
    )


def _is_plain_mark(node: ast.expr, context: PythonFileContext) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    name = context.imports.resolved_qualified_name(target)
    if name is None or not name.startswith("pytest.mark."):
        return False
    return name != _MARK or not (isinstance(node, ast.Call) and (node.args or node.keywords))


def _runs_in_auto_mode(context: PythonFileContext, tree: ast.Module) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    if config is None or not config.asyncio_auto or _reads_marks(tree):
        return False
    for directory in context.path.absolute().parents:
        if not _keeps_marks(directory / "conftest.py"):
            return False
        if directory == config.directory:
            break
    return True


def _keeps_marks(conftest: Path) -> bool:
    if not conftest.is_file():
        return True
    try:
        return not _reads_marks(ast.parse(conftest.read_text(encoding="utf-8")))
    except OSError, UnicodeError, SyntaxError:
        return False


def _reads_marks(tree: ast.Module) -> bool:
    return any(_reads_mark(node) for node in walk_ast(tree))


def _reads_mark(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(attr=attribute) if attribute in _MARK_COLLECTIONS:
            return True
        case ast.Call(func=ast.Attribute(attr=method), args=[ast.Constant(value=str(name)), *_]) if (
            method in _MARK_READERS
        ):
            return name == "asyncio"
        case ast.Call(func=ast.Attribute(attr=method)) if method in _MARK_READERS:
            return True
        case ast.Call(func=ast.Attribute(attr="add_marker"), args=[mark, *_], keywords=keywords):
            added_first = any(
                keyword.arg == "append" and isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                for keyword in keywords
            )
            added = ast.unparse(mark)
            return not added_first and ("asyncio" in added or not added.startswith(("pytest.mark.", "'")))
        case _:
            return False


def _build_fix(mark: ast.expr, context: PythonFileContext, comments: frozenset[int]) -> tuple[Fix, ...]:
    line = mark.lineno
    text = StringIO(context.source, newline="").readlines()[line - 1]
    if (
        mark.end_lineno != line
        or text.strip() != f"@{ast.get_source_segment(context.source, mark)}"
        or not comments.isdisjoint(range(line - 1, line + 2))
    ):
        return ()
    return (
        Fix(
            "Delete the redundant asyncio mark",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (TextEdit(line, 1, line + 1, 1, ""),),
        ),
    )
