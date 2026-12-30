import ast
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._annotation_semantics import bit_or_members
from sarj_python_lint.rules._ast_index import children as iter_children, walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_config import conftest_trees, is_fixture_name
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


_PAIR_LENGTH: Final = 2
_EXCLUDED_ASYNC_MARKS: Final = frozenset({"asyncio", "anyio", "trio"})
_EXCLUDED_MARK_QUALIFIED: Final = frozenset(f"pytest.mark.{mark}" for mark in _EXCLUDED_ASYNC_MARKS)
_MARK_READERS: Final = frozenset({"get_closest_marker", "iter_markers", "iter_markers_with_node"})
_MARK_COLLECTIONS: Final = frozenset({"keywords", "own_markers"})
_ASYNC_TEST_HOOKS: Final = frozenset({"event_loop_policy", "pytest_asyncio_loop_factories", "pytest_pyfunc_call"})
_FRAME_INTROSPECTION: Final = frozenset({"locals", "vars", "dir", "currentframe", "_getframe", "super"})
_TASK_STARTERS: Final = frozenset(
    {
        "call_at",
        "call_later",
        "call_soon",
        "call_soon_threadsafe",
        "create_task",
        "ensure_future",
        "start_server",
    }
)
_LOOP_SENSITIVE_NAMES: Final = frozenset(
    {
        *_TASK_STARTERS,
        "all_tasks",
        "current_task",
        "get_event_loop",
        "get_loop",
        "get_running_loop",
        "get_stack",
        "is_closed",
        "is_running",
        "stack",
    }
)
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_STRING_STARTS: Final = frozenset({tokenize.FSTRING_START, tokenize.TSTRING_START})
_STRING_ENDS: Final = frozenset({tokenize.FSTRING_END, tokenize.TSTRING_END})
_PATH: Final = "tests/test_reply.py"
_AUTO: Final = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
_HAND_RUN: Final = """\
import asyncio

from app.reply import reply


def test_reply() -> None:
    async def run() -> None:
        assert await reply("Sara") == "Hello Sara"

    asyncio.run(run())
"""
_ASYNC_TEST: Final = """\
import asyncio

from app.reply import reply


async def test_reply() -> None:
    assert await reply("Sara") == "Hello Sara"
"""
_RETURNS_VALUE: Final = """\
import asyncio

from app.reply import reply


def test_reply() -> None:
    async def run() -> str:
        return await reply("Sara")

    assert asyncio.run(run()) == "Hello Sara"
"""
_HYPOTHESIS: Final = """\
import asyncio
from hypothesis import given, strategies as st

from app.reply import reply


@given(name=st.text())
def test_reply(name: str) -> None:
    async def run() -> None:
        assert await reply(name) == f"Hello {name}"

    asyncio.run(run())
"""


class _HandRunTest(NamedTuple):
    test: ast.FunctionDef
    inner: ast.AsyncFunctionDef
    call_stmt: ast.Expr


class _SourceTokens(NamedTuple):
    comments: frozenset[int]
    continuations: frozenset[int]


@final
class NoHandRunCoroutineTest(Rule):
    id = "no-hand-run-coroutine-test"
    code = "SARJ810"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write an `async def` test directly instead of wrapping a coroutine in `asyncio.run(...)`.",
        rationale=(
            'With `asyncio_mode = "auto"`, pytest-asyncio already runs `async def` tests on a fresh event loop. '
            "Defining an inner coroutine just to pass it to `asyncio.run(...)` adds boilerplate and an extra "
            "indentation level."
        ),
        remediation=(
            "Make the test function `async def`, move the inner coroutine's body out one indentation level, "
            "and delete `asyncio.run(...)` (and `import asyncio` if nothing else uses it)."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                'Reads the nearest pytest configuration above the test and reports only when `asyncio_mode = "auto"` '
                'is active with function-scoped test loops (`asyncio_default_test_loop_scope` omitted or `"function"`). '
                "Command-line `-c` or `--asyncio-mode` overrides and external plugins are not read."
            ),
            (
                "Reports only collected pytest test files (`test_*.py` or `*_test.py`) with synchronous tests whose "
                "body ends in an undecorated zero-argument `async def` returning nothing followed by a bare "
                "`asyncio.run(<inner>())` with no keyword arguments. Tests referenced elsewhere in the module, opted out "
                "via `__test__ = False`, decorated with non-pytest decorators such as Hypothesis `@given`, inside "
                "subclasses or classes with `__init__`/`__new__`/keywords, or using `asyncio`/`anyio`/`trio` marks "
                "stay silent."
            ),
            (
                "Before the coroutine, only a docstring and plain local classes are allowed. Classes with bases, "
                "decorators, computed attributes or custom method decorators stay silent. With local classes, "
                "the coroutine must await work. The rule skips these cases if they inspect the loop, task or stack, "
                "start tasks or callbacks, or if the module or a `conftest.py` defines an async fixture. Review "
                "the conversion by hand because class definitions move inside the running loop and methods can "
                "capture new names when the coroutine is inlined. No autofix is offered for these cases."
            ),
            (
                "Reports nothing when the test module or a `conftest.py` up to the pytest configuration reads "
                "async markers, attaches async/unknown markers, or defines `pytest_pyfunc_call`, "
                "`pytest_asyncio_loop_factories` or `event_loop_policy`. Fixtures defined in other files that start "
                "their own event loop are not tracked."
            ),
            (
                "Safe autofix converts the test to `async def` and dedents the inner body. It is withheld when "
                "comments sit on the dropped `async def` or `asyncio.run(...)` lines, when the inner body contains "
                "multiline string continuations or uneven indentation, when the module names a function that starts a task or callback, such as `create_task`, "
                "that may outlive the coroutine, or when the module or a `conftest.py` defines an `async def` fixture, "
                "whose own tasks would then run during the test. Tasks started inside the tested code, and async fixtures "
                "of plugins, imported from another module or made through an alias, are not visible. The fix leaves an unused `import asyncio` to Ruff F401."
            ),
        ),
        examples={
            "hand-run-in-auto-mode": RuleExample(
                title="Auto mode runs async tests without asyncio.run",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _AUTO, _PATH: _HAND_RUN},
                fixed_files={"pyproject.toml": _AUTO, _PATH: _ASYNC_TEST},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "strict-mode": RuleExample(
                title="Strict mode keeps asyncio.run",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _AUTO.replace("auto", "strict"), _PATH: _HAND_RUN},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "returns-value": RuleExample(
                title="Assertion runs after asyncio.run returns",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _AUTO, _PATH: _RETURNS_VALUE},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
            "hypothesis-decorator": RuleExample(
                title="Hypothesis calls tests synchronously",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _AUTO, _PATH: _HYPOTHESIS},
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
            or not _is_collected_test_file(context.path)
            or context.generated
            or context.tree is None
            or _module_opts_out(context.tree.body)
        ):
            return []
        referenced = _referenced_names(context)
        candidates = [
            candidate
            for test in collected_tests(context.tree.body)
            if test.name not in referenced and (candidate := _match_hand_run(test, context)) is not None
        ]
        if not candidates or not _module_allows_async_tests(context) or not _runs_in_auto_mode(context, context.tree):
            return []
        lines = StringIO(context.source, newline="").readlines()
        tokens = _scan_source_tokens(context.source)
        return [
            Diagnostic(
                path=context.path,
                line=candidate.test.lineno,
                col=candidate.test.col_offset + 1,
                code=self.code,
                message=(
                    'Make this test `async def` directly; `asyncio_mode = "auto"` runs it without '
                    "an inner coroutine and `asyncio.run(...)`"
                ),
                severity=Severity.WARNING,
                fixes=_build_fix(candidate, context, lines, tokens),
            )
            for candidate in candidates
        ]


def _is_collected_test_file(path: Path) -> bool:
    return is_test_path(path) and (path.name.startswith("test_") or path.name.endswith("_test.py"))


def _module_opts_out(statements: list[ast.stmt]) -> bool:
    return any(_sets_dunder_test_non_true(statement) for statement in statements)


def _sets_dunder_test_non_true(statement: ast.stmt) -> bool:
    match statement:
        case ast.Assign(targets=targets, value=value):
            return any(isinstance(target, ast.Name) and target.id == "__test__" for target in targets) and not (
                isinstance(value, ast.Constant) and value.value is True
            )
        case ast.AnnAssign(target=ast.Name(id="__test__"), value=value):
            return not (isinstance(value, ast.Constant) and value.value is True)
        case _:
            return False


def _referenced_names(context: PythonFileContext) -> frozenset[str]:
    names = {node.id for node in context.nodes(ast.Name)}
    names.update(node.attr for node in context.nodes(ast.Attribute))
    return frozenset(names)


def _match_hand_run(test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> _HandRunTest | None:
    if (
        not isinstance(test, ast.FunctionDef)
        or (test.returns is not None and not _is_none_constant(test.returns))
        or not _enclosing_classes_allow_async(test, context)
        or not all(_is_allowed_test_decorator(decorator, context) for decorator in test.decorator_list)
    ):
        return None
    has_outer_docstring = bool(test.body) and _is_docstring_stmt(test.body[0])
    statements = test.body[1:] if has_outer_docstring else test.body
    if len(statements) < _PAIR_LENGTH:
        return None
    *prefix, first, second = statements
    if (
        not isinstance(first, ast.AsyncFunctionDef)
        or not isinstance(second, ast.Expr)
        or not _is_plain_inner_coroutine(first, has_outer_docstring=has_outer_docstring)
    ):
        return None
    test_params = _parameter_names(test.args)
    if (
        not _is_bare_asyncio_run(second.value, first.name, test_params, context, verify_binding=bool(prefix))
        or not _inner_body_is_safe(first, test_params, require_async_work=bool(prefix))
        or (prefix and not _plain_local_classes(prefix, first, test_params, context))
    ):
        return None
    return _HandRunTest(test, first, second)


def _plain_local_classes(
    prefix: list[ast.stmt], inner: ast.AsyncFunctionDef, test_params: frozenset[str], context: PythonFileContext
) -> bool:
    runtime = RuntimeNames(context)
    if any(_depends_on_loop_or_task(node, runtime) for node in walk_ast(inner)):
        return False
    bindings = context.binding_inventory.bindings.get(inner, {})
    if any(name.startswith("__") for name in bindings):
        return False
    names = {inner.name}
    for stmt in prefix:
        if (
            not isinstance(stmt, ast.ClassDef)
            or stmt.name in names
            or stmt.name in bindings
            or not _plain_class_definition(stmt, context)
            or any(
                _node_blocks_inlining(node, inner.name)
                or _depends_on_loop_or_task(node, runtime)
                or (isinstance(node, ast.Name) and (node.id in bindings or node.id.startswith("__")))
                for node in walk_ast(stmt)
            )
        ):
            return False
        names.add(stmt.name)
    return names.isdisjoint(test_params) and context.tree is not None and not _has_async_fixtures(context.tree, context)


def _depends_on_loop_or_task(node: ast.AST, runtime: RuntimeNames) -> bool:
    match node:
        case ast.Attribute(attr=attr):
            return attr in _LOOP_SENSITIVE_NAMES or (attr == "Task" and runtime.qualified(node) == "asyncio.Task")
        case ast.Name(ctx=ast.Load()):
            name = runtime.qualified(node)
            return name is not None and (name == "asyncio.Task" or name.rpartition(".")[2] in _LOOP_SENSITIVE_NAMES)
        case _:
            return False


def _plain_class_definition(stmt: ast.ClassDef, context: PythonFileContext) -> bool:
    return not (stmt.bases or stmt.keywords or stmt.decorator_list or stmt.type_params) and all(
        _plain_class_member(member, context) for member in stmt.body
    )


def _plain_class_member(member: ast.stmt, context: PythonFileContext) -> bool:
    match member:
        case ast.Pass() | ast.Assign(targets=[ast.Name()], value=ast.Constant()):
            return True
        case ast.Assign(targets=[ast.Name()], value=ast.Dict(keys=keys, values=values)):
            return all(isinstance(item, ast.Constant) for item in (*keys, *values))
        case ast.FunctionDef(type_params=[]) | ast.AsyncFunctionDef(type_params=[]):
            match member.decorator_list:
                case [ast.Name(id="staticmethod")]:
                    if not context.imports.builtin_is_unshadowed("staticmethod"):
                        return False
                case [_, *_]:
                    return False
                case _:
                    pass
            annotations = [arg.annotation for arg in iter_children(member.args) if isinstance(arg, ast.arg)]
            return all(
                value is None or isinstance(value, ast.Constant)
                for value in (*member.args.defaults, *member.args.kw_defaults)
            ) and all(_plain_annotation(annotation, context) for annotation in (*annotations, member.returns))
        case _:
            return _is_docstring_stmt(member)


def _plain_annotation(annotation: ast.expr | None, context: PythonFileContext) -> bool:
    if annotation is None or isinstance(annotation, ast.Name | ast.Constant):
        return True
    return all(
        _is_none_constant(part)
        or (
            isinstance(part, ast.Name)
            and part.id in {"bool", "bytes", "float", "int", "str"}
            and context.imports.builtin_is_unshadowed(part.id)
        )
        for part in bit_or_members(annotation)
    )


def _enclosing_classes_allow_async(test: ast.FunctionDef, context: PythonFileContext) -> bool:
    owner = context.parents.get(test)
    while isinstance(owner, ast.ClassDef):
        if (
            owner.bases
            or owner.keywords
            or _module_opts_out(owner.body)
            or _class_defines_constructor(owner.body)
            or not all(_is_allowed_test_decorator(decorator, context) for decorator in owner.decorator_list)
        ):
            return False
        owner = context.parents.get(owner)
    return True


def _class_defines_constructor(statements: list[ast.stmt]) -> bool:
    return any(
        isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name in {"__init__", "__new__"}
        for statement in statements
    )


def _is_allowed_test_decorator(decorator: ast.expr, context: PythonFileContext) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    name = context.imports.resolved_qualified_name(target)
    if name is None or not name.startswith("pytest.mark.") or name.rsplit(".", 1)[-1] in _EXCLUDED_ASYNC_MARKS:
        return False
    return not _decorator_may_attach_async_mark(decorator, context)


def _decorator_may_attach_async_mark(decorator: ast.expr, context: PythonFileContext) -> bool:
    return any(
        _node_names_excluded_mark(child, context)
        or (isinstance(child, ast.keyword) and child.arg == "marks" and not _marks_expr_is_safe(child.value, context))
        for child in walk_ast(decorator)
    )


def _node_names_excluded_mark(node: ast.AST, context: PythonFileContext) -> bool:
    if isinstance(node, ast.Attribute | ast.Name) and (
        context.imports.resolved_qualified_name(node) in _EXCLUDED_MARK_QUALIFIED
    ):
        return True
    return isinstance(node, ast.Attribute) and node.attr in _EXCLUDED_ASYNC_MARKS


def _marks_expr_is_safe(node: ast.expr, context: PythonFileContext) -> bool:
    match node:
        case ast.List(elts=items) | ast.Tuple(elts=items):
            return all(_marks_expr_is_safe(item, context) for item in items)
        case _:
            target = node.func if isinstance(node, ast.Call) else node
            name = context.imports.resolved_qualified_name(target)
            return name is not None and name.startswith("pytest.mark.") and name not in _EXCLUDED_MARK_QUALIFIED


def _is_plain_inner_coroutine(inner: ast.AsyncFunctionDef, *, has_outer_docstring: bool) -> bool:
    if (
        inner.decorator_list
        or inner.type_params
        or _has_parameters(inner.args)
        or (inner.returns is not None and not _is_none_constant(inner.returns))
    ):
        return False
    return not (has_outer_docstring and _is_docstring_stmt(inner.body[0]))


def _has_parameters(args: ast.arguments) -> bool:
    return bool(args.posonlyargs or args.args or args.vararg or args.kwonlyargs or args.kwarg)


def _is_bare_asyncio_run(
    expr: ast.expr, inner_name: str, test_params: frozenset[str], context: PythonFileContext, *, verify_binding: bool
) -> bool:
    if not isinstance(expr, ast.Call) or expr.keywords or len(expr.args) != 1:
        return False
    argument = expr.args[0]
    if (
        not isinstance(argument, ast.Call)
        or not isinstance(argument.func, ast.Name)
        or argument.func.id != inner_name
        or argument.args
        or argument.keywords
    ):
        return False
    root = _root_name(expr.func)
    if (
        root is None
        or root == inner_name
        or root in test_params
        or context.imports.resolved_qualified_name(expr.func) != "asyncio.run"
    ):
        return False
    return not verify_binding or (
        not root.startswith("__") and RuntimeNames(context).imported_qualified(expr.func) == "asyncio.run"
    )


def _inner_body_is_safe(inner: ast.AsyncFunctionDef, test_params: frozenset[str], *, require_async_work: bool) -> bool:
    stack: list[ast.AST] = list(inner.body)
    has_async_work = False
    while stack:
        current = stack.pop()
        if _own_scope_node_blocks_inlining(current, test_params):
            return False
        if isinstance(current, ast.Await | ast.AsyncFor | ast.AsyncWith):
            has_async_work = True
        if not isinstance(current, _NESTED_SCOPES):
            stack.extend(iter_children(current))
    if require_async_work and not has_async_work:
        return False
    return not any(_node_blocks_inlining(node, inner.name) for statement in inner.body for node in walk_ast(statement))


def _own_scope_node_blocks_inlining(node: ast.AST, test_params: frozenset[str]) -> bool:
    if (
        (isinstance(node, ast.Return) and node.value is not None)
        or isinstance(node, ast.Yield | ast.YieldFrom | ast.Nonlocal)
        or (isinstance(node, ast.Global) and not test_params.isdisjoint(node.names))
    ):
        return True
    return bool(test_params) and not test_params.isdisjoint(_bound_names_on_node(node))


def _bound_names_on_node(node: ast.AST) -> frozenset[str]:
    match node:
        case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
            return frozenset({name})
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return frozenset({name})
        case ast.ExceptHandler(name=str(name)):
            return frozenset({name})
        case ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)) | ast.MatchMapping(rest=str(name)):
            return frozenset({name})
        case ast.alias(name=name, asname=asname):
            return frozenset({asname or name.split(".", 1)[0]})
        case _:
            return frozenset()


def _node_blocks_inlining(node: ast.AST, inner_name: str) -> bool:
    match node:
        case ast.Name(id=name):
            return name == inner_name
        case ast.Nonlocal(names=names) | ast.Global(names=names):
            return inner_name in names
        case ast.Call(func=func):
            return _is_frame_introspection(func)
        case _:
            return False


def _is_frame_introspection(func: ast.expr) -> bool:
    match func:
        case ast.Name(id=name):
            return name in _FRAME_INTROSPECTION
        case ast.Attribute(attr=name):
            return name in _FRAME_INTROSPECTION
        case _:
            return False


def _module_allows_async_tests(context: PythonFileContext) -> bool:
    if context.has_wildcard_import:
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
        if not all(_is_allowed_test_decorator(mark, context) for mark in marks):
            return False
    return True


def _runs_in_auto_mode(context: PythonFileContext, tree: ast.Module) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    if (
        config is None
        or not config.asyncio_auto
        or not config.asyncio_function_loop_scope
        or _hooks_control_async_tests(tree)
    ):
        return False
    for directory in context.path.absolute().parents:
        if not _conftest_allows_async(directory / "conftest.py"):
            return False
        if directory == config.directory:
            break
    return True


def _conftest_allows_async(conftest: Path) -> bool:
    if not conftest.is_file():
        return True
    try:
        return not _hooks_control_async_tests(ast.parse(conftest.read_text(encoding="utf-8")))
    except OSError, UnicodeError, SyntaxError:
        return False


def _hooks_control_async_tests(tree: ast.Module) -> bool:
    return any(_controls_async_tests(node) for node in walk_ast(tree))


def _controls_async_tests(node: ast.AST) -> bool:
    match node:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name in _ASYNC_TEST_HOOKS:
            return True
        case ast.Attribute(attr=attribute) if attribute in _MARK_COLLECTIONS:
            return True
        case ast.Call(func=ast.Attribute(attr=method), args=[ast.Constant(value=str(name)), *_], keywords=[]) if (
            method in _MARK_READERS
        ):
            return name in _EXCLUDED_ASYNC_MARKS
        case ast.Call(func=ast.Attribute(attr=method)) if method in _MARK_READERS:
            return True
        case ast.Call(func=ast.Attribute(attr="add_marker")) as call:
            return _add_marker_may_affect_async(call)
        case _:
            return False


def _add_marker_may_affect_async(call: ast.Call) -> bool:
    mark = call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "marker"), None)
    if mark is None:
        return True
    added = ast.unparse(mark)
    if any(token in added for token in _EXCLUDED_ASYNC_MARKS):
        return True
    return not added.startswith(("pytest.mark.", "'", '"'))


def _build_fix(
    candidate: _HandRunTest,
    context: PythonFileContext,
    lines: list[str],
    tokens: _SourceTokens,
) -> tuple[Fix, ...]:
    if any(isinstance(stmt, ast.ClassDef) for stmt in candidate.test.body):
        return ()
    test, inner, call_stmt = candidate
    if (
        inner.end_lineno is None
        or call_stmt.end_lineno is None
        or context.tree is None
        or _starts_a_task(context.tree, context)
        or _has_async_fixtures(context.tree, context)
    ):
        return ()
    body_start_line = _statement_start_line(inner.body[0])
    header_end_line = _def_header_end_line(lines, inner.lineno, body_start_line)
    if header_end_line is None or not _can_rewrite_layout(candidate, lines, body_start_line, header_end_line):
        return ()
    call_segment = ast.get_source_segment(context.source, call_stmt)
    if (
        call_segment is None
        or "".join(lines[call_stmt.lineno - 1 : call_stmt.end_lineno]).strip() != call_segment.strip()
        or not tokens.comments.isdisjoint(range(inner.lineno, header_end_line + 1))
        or not tokens.comments.isdisjoint(range(inner.end_lineno + 1, call_stmt.end_lineno + 1))
        or not tokens.continuations.isdisjoint(range(header_end_line + 1, inner.end_lineno + 1))
    ):
        return ()
    first_kept_line = _first_non_blank_line(lines, header_end_line + 1, body_start_line)
    if (dedent_edits := _dedent_edits(lines, inner, first_kept_line)) is None:
        return ()
    return (
        Fix(
            "Make the test `async def` and inline the inner coroutine body",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (
                TextEdit(test.lineno, test.col_offset + 1, test.lineno, test.col_offset + 1, "async "),
                TextEdit(inner.lineno, 1, first_kept_line, 1, ""),
                *dedent_edits,
                _tail_delete_edit(lines, inner.end_lineno, call_stmt.end_lineno),
            ),
        ),
    )


def _starts_a_task(tree: ast.Module, context: PythonFileContext) -> bool:
    return any(
        isinstance(node, ast.Name | ast.Attribute)
        and (terminal_name(node) in _TASK_STARTERS or context.imports.resolved_qualified_name(node) == "asyncio.Task")
        for node in walk_ast(tree)
    )


def _has_async_fixtures(tree: ast.Module, context: PythonFileContext) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    return any(
        module is None or any(_is_async_fixture(node) for node in walk_ast(module))
        for module in (tree, *conftest_trees(context.path, config))
    )


def _is_async_fixture(node: ast.AST) -> bool:
    return isinstance(node, ast.AsyncFunctionDef) and any(
        is_fixture_name(decorator.func if isinstance(decorator, ast.Call) else decorator)
        for decorator in node.decorator_list
    )


def _can_rewrite_layout(candidate: _HandRunTest, lines: list[str], body_start_line: int, header_end_line: int) -> bool:
    test, inner, call_stmt = candidate
    if (
        inner.end_lineno is None
        or inner.lineno <= test.lineno
        or body_start_line <= header_end_line
        or call_stmt.lineno <= inner.end_lineno
    ):
        return False
    outer_ok = test.body[0] is inner or (test.body[0].end_lineno is not None and inner.lineno > test.body[0].end_lineno)
    return (
        outer_ok
        and lines[test.lineno - 1].encode("utf-8")[test.col_offset :].startswith(b"def ")
        and lines[inner.lineno - 1].startswith(f"{' ' * inner.col_offset}async def ")
    )


def _statement_start_line(statement: ast.stmt) -> int:
    if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and statement.decorator_list:
        return min(decorator.lineno for decorator in statement.decorator_list)
    return statement.lineno


def _def_header_end_line(lines: list[str], start_line: int, stop_line: int) -> int | None:
    if start_line >= stop_line:
        return None
    chunk = "".join(lines[start_line - 1 : stop_line - 1])
    try:
        tokens = list(tokenize.generate_tokens(StringIO(chunk, newline="").readline))
    except tokenize.TokenError:
        return None
    depth = 0
    for token in tokens:
        if token.type != tokenize.OP:
            continue
        if token.string in {"(", "[", "{"}:
            depth += 1
        elif token.string in {")", "]", "}"}:
            depth -= 1
        elif token.string == ":" and depth == 0:
            return start_line + token.start[0] - 1
    return None


def _first_non_blank_line(lines: list[str], start_line: int, stop_line: int) -> int:
    return next((line_no for line_no in range(start_line, stop_line) if lines[line_no - 1].strip()), stop_line)


def _dedent_edits(lines: list[str], inner: ast.AsyncFunctionDef, first_kept_line: int) -> tuple[TextEdit, ...] | None:
    if inner.end_lineno is None:
        return None
    step = inner.body[0].col_offset - inner.col_offset
    if step <= 0 or not lines[inner.body[0].lineno - 1].startswith(" " * inner.body[0].col_offset):
        return None
    indent_step = " " * step
    edits: list[TextEdit] = []
    for line_no in range(first_kept_line, inner.end_lineno + 1):
        line = lines[line_no - 1]
        if not line.strip():
            if len(stripped := line.rstrip("\r\n")) > 0:
                edits.append(TextEdit(line_no, 1, line_no, len(stripped.encode("utf-8")) + 1, ""))
            continue
        if not line.startswith(indent_step):
            return None
        edits.append(TextEdit(line_no, 1, line_no, step + 1, ""))
    return tuple(edits)


def _tail_delete_edit(lines: list[str], inner_end_line: int, call_end_line: int) -> TextEdit:
    last_call_line = lines[call_end_line - 1]
    if last_call_line.endswith(("\n", "\r")):
        return TextEdit(inner_end_line + 1, 1, call_end_line + 1, 1, "")
    last_body_no_eol = lines[inner_end_line - 1].rstrip("\r\n")
    last_call_no_eol = last_call_line.rstrip("\r\n")
    return TextEdit(
        inner_end_line,
        len(last_body_no_eol.encode("utf-8")) + 1,
        call_end_line,
        len(last_call_no_eol.encode("utf-8")) + 1,
        "",
    )


def _scan_source_tokens(source: str) -> _SourceTokens:
    opened: list[int] = []
    comments: set[int] = set()
    continuations: set[int] = set()
    for token in tokenize.generate_tokens(StringIO(source, newline="").readline):
        if token.type == tokenize.COMMENT:
            comments.add(token.start[0])
        elif token.type in _STRING_STARTS:
            opened.append(token.start[0])
        elif token.type in _STRING_ENDS and opened:
            continuations.update(range(opened.pop() + 1, token.end[0] + 1))
        elif token.type == tokenize.STRING:
            continuations.update(range(token.start[0] + 1, token.end[0] + 1))
    return _SourceTokens(frozenset(comments), frozenset(continuations))


def _parameter_names(args: ast.arguments) -> frozenset[str]:
    names = [argument.arg for argument in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    return frozenset(names)


def _root_name(node: ast.expr) -> str | None:
    current = node
    while isinstance(current, ast.Attribute):
        current = current.value
    return current.id if isinstance(current, ast.Name) else None


def _is_none_constant(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _is_docstring_stmt(stmt: ast.stmt) -> bool:
    return isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)
