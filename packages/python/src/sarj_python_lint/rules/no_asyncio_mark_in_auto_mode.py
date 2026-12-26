import ast
from dataclasses import dataclass
from io import StringIO
import tomllib
from typing import TYPE_CHECKING, Final, TypeIs, final, override
from warnings import catch_warnings, simplefilter

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.json_boundary import is_object_mapping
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
from sarj_python_lint.rules._ast_index import children as iter_children, walk as walk_ast
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pytest import collected_tests
from sarj_python_lint.rules._pytest_config import is_fixture_name
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._pytest_config import PytestConfig


_MARK: Final = "pytest.mark.asyncio"
_PAIR_ARGS_COUNT: Final = 2
_PARAMETRIZE_ARGVALUES_COUNT: Final = 2
_TYPE_SUBCLASS_ARGS_COUNT: Final = 3
_EXCLUDED_ASYNC_MARKS: Final = frozenset({"asyncio", "anyio", "trio"})
_EXCLUDED_MARK_QUALIFIED: Final = frozenset(f"pytest.mark.{mark}" for mark in _EXCLUDED_ASYNC_MARKS)
_NOOP_ASYNCIO_KWARGS: Final = frozenset({"loop_scope", "loop_factories"})
_MARK_READERS: Final = frozenset({"get_closest_marker", "iter_markers", "iter_markers_with_node"})
_ASYNC_OPTION_NAMES: Final = frozenset({"asyncio_mode", "asyncio_default_test_loop_scope"})
_MARK_STRINGS: Final = frozenset({"pytestmark", "own_markers", "add_marker", "pluginmanager", *_MARK_READERS})
_NON_HOOK_PYTEST_NAMES: Final = frozenset({"pytest_asyncio", "pytest_plugins"})
_SAFE_PARAM_BUILTINS: Final = frozenset(
    {"bool", "bytes", "dict", "float", "frozenset", "int", "list", "set", "str", "tuple"}
)
_UNCONDITIONAL_HOOKS: Final = frozenset(
    {"pytest_pycollect_makeitem", "pytest_pycollect_makemodule", "pytest_pyfunc_call"}
)
_XUNIT_MODULE_HOOKS: Final = frozenset({"setup_function", "teardown_function", "setup_module", "teardown_module"})
_XUNIT_METHOD_HOOKS: Final = frozenset({"setup_method", "teardown_method"})
_XUNIT_CLASS_METHOD_HOOKS: Final = frozenset({"setup_class", "teardown_class"})
_XUNIT_CLASS_HOOKS: Final = _XUNIT_METHOD_HOOKS | _XUNIT_CLASS_METHOD_HOOKS
_CONTAINER_MUTATORS: Final = frozenset({"append", "extend", "insert", "add", "update", "setdefault"})
_SAFE_HOOK_BUILTINS: Final = frozenset(
    {
        "abs",
        "all",
        "any",
        "bool",
        "bytes",
        "dict",
        "enumerate",
        "float",
        "frozenset",
        "int",
        "isinstance",
        "issubclass",
        "len",
        "list",
        "map",
        "max",
        "min",
        "print",
        "range",
        "repr",
        "reversed",
        "set",
        "sorted",
        "str",
        "sum",
        "tuple",
        "zip",
    }
)
_SAFE_KEY_BUILTINS: Final = frozenset({"abs", "bool", "float", "int", "len", "str"})
_SAFE_STDLIB_MODULES: Final = frozenset(
    {
        "collections",
        "contextlib",
        "functools",
        "gc",
        "hashlib",
        "heapq",
        "json",
        "logging",
        "math",
        "pathlib",
        "re",
        "socket",
        "time",
        "uuid",
    }
)
_UNSAFE_EXTERNAL_MODULES: Final = frozenset(
    {"builtins", "importlib", "pluggy", "pytest", "_pytest", "pytest_asyncio", "sys", "unittest"}
)
_SAFE_LOCAL_FUNC_DECORATORS: Final = frozenset(
    {
        "contextlib.contextmanager",
        "contextlib.asynccontextmanager",
        "functools.cache",
        "functools.lru_cache",
    }
)
_SAFE_PURE_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "as_posix",
        "close",
        "copy",
        "decode",
        "difference",
        "encode",
        "endswith",
        "exists",
        "extend",
        "flush",
        "format",
        "get",
        "getLogger",
        "glob",
        "hexdigest",
        "intersection",
        "is_dir",
        "is_file",
        "is_relative_to",
        "isdisjoint",
        "items",
        "join",
        "keys",
        "lower",
        "lstrip",
        "partition",
        "pop",
        "read_bytes",
        "read_text",
        "removeprefix",
        "removesuffix",
        "replace",
        "resolve",
        "rglob",
        "rpartition",
        "rsplit",
        "rstrip",
        "setLevel",
        "setdefault",
        "setsockopt",
        "split",
        "splitlines",
        "startswith",
        "strip",
        "union",
        "update",
        "upper",
        "values",
        "with_name",
        "with_suffix",
        "write_bytes",
        "write_line",
        "write_text",
    }
)
_PURE_DATA_ATTRS: Final = frozenset(
    {
        "args",
        "cached_durations",
        "exitstatus",
        "failed",
        "fixturenames",
        "fspath",
        "location",
        "longreprtext",
        "name",
        "nodeid",
        "originalname",
        "outcome",
        "param",
        "passed",
        "path",
        "rootpath",
        "skipped",
        "when",
    }
)
_UNSAFE_DYNAMIC_ATTRS: Final = frozenset({"keywords", "own_markers", "pluginmanager", "pytestmark", "_inicache"})
_SKIP_SCAN_DIRS: Final = frozenset({".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache"})
_MAX_CALL_DEPTH: Final = 16
_MAX_ANCESTORS: Final = 24
_MAX_REEXPORT_DEPTH: Final = 4
_SAFE_CALLBACK_BUILTINS: Final = frozenset({"str", "bytes", "int", "float", "list", "tuple", "set", "dict"})
_SAFE_CONTAINER_BUILTINS: Final = frozenset(
    {"list", "dict", "set", "frozenset", "str", "bytes", "Path", "PurePath", "defaultdict", "Counter", "deque"}
)
_SAFE_CONTAINER_QUALIFIED: Final = frozenset(
    {
        ("collections", "defaultdict"),
        ("collections", "Counter"),
        ("collections", "deque"),
        ("pathlib", "Path"),
        ("pathlib", "PurePath"),
    }
)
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


@dataclass(frozen=True, slots=True)
class _ResolvedPlugin:
    path: Path
    tree: ast.Module | None


@final
class NoAsyncioMarkInAutoMode(Rule):
    id = "no-asyncio-mark-in-auto-mode"
    code = "SARJ805"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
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
                "asyncio or loads a plugin via `-p` (other than `-p no:...`), can choose another mode or load hooks."
            ),
            (
                "Reports only collected pytest test files (`test_*.py` or `*_test.py`), skipping modules and classes "
                "that opt out with `__test__ = False` (including post-definition assignments) or classes that define "
                "`__init__` or `__new__`. Reports bare `@pytest.mark.asyncio`, `@pytest.mark.asyncio()`, "
                "`@pytest.mark.asyncio(loop_scope=None)`, and `@pytest.mark.asyncio(loop_factories=None)`."
            ),
            (
                "Reports nothing when the test module, an ancestor `conftest.py` up to the configuration, or a "
                "local plugin declared in `pytest_plugins` or `addopts -p` reads or inspects marks "
                "(`get_closest_marker`, `iter_markers`, `iter_markers_with_node`, `own_markers`, `keywords`, "
                "`pytestmark`), attaches an asyncio or unknown mark, mutates `option` or `_inicache`, registers "
                "external plugins via `pluginmanager`, imports/assigns/star-imports `pytest_*` hooks, decorates hooks "
                "with unknown decorators, re-exports unverified fixtures, or defines hooks or module/class fixtures "
                "that pass pytest objects or callbacks to unverified external helpers (including across `conftest.py` "
                "and plugin fixtures that return or yield `request` or its node/function). Dynamic or unresolvable "
                "plugin declarations also abstain; third-party plugins installed via entry points and third-party "
                "installed fixtures imported directly into a test module are not read."
            ),
            (
                "Reports nothing when module `pytestmark`, an enclosing class `pytestmark` or decorator, or another "
                "decorator on the test is not a proven plain `pytest.mark.<name>` mark (excluding `anyio`/`trio`, "
                "non-plain `pytest.param(..., marks=...)` arguments, and `@pytest.mark.parametrize` `argvalues` "
                "containing opaque calls or non-local names that may carry `ParameterSet` marks), when an enclosing "
                "class has base classes, keywords such as `metaclass=...`, or subclasses in the module, or when the "
                "file has a star import or a non-local scoped asyncio mark."
            ),
            (
                "Safe autofix deletes the decorator line. It is withheld when a comment is on that line or next to it "
                "or when the decorator spans multiple lines, and it leaves an unused `import pytest` to Ruff F401."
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
            or not _is_collected_test_file(context.path)
            or context.generated
            or context.tree is None
            or _module_opts_out(context.tree.body)
        ):
            return []
        runtime = RuntimeNames(context)
        marks = [
            mark for test in collected_tests(context.tree.body) for mark in _redundant_marks(test, context, runtime)
        ]
        if not marks or not _module_marks_are_plain(context, runtime) or not _runs_in_auto_mode(context, context.tree):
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
                severity=Severity.ERROR,
                fixes=_build_fix(mark, context, comments),
            )
            for mark in marks
        ]


def _is_collected_test_file(path: Path) -> bool:
    return is_test_path(path) and (path.name.startswith("test_") or path.name.endswith("_test.py"))


def _module_opts_out(statements: Sequence[ast.stmt]) -> bool:
    return any(_sets_dunder_test_non_true(statement) for statement in _iter_runtime_statements(statements))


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


def _redundant_marks(
    test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, runtime: RuntimeNames
) -> list[ast.expr]:
    if not isinstance(test, ast.AsyncFunctionDef) or _has_attr_reference(test.name, "__test__", context):
        return []
    is_method = isinstance(context.parents.get(test), ast.ClassDef)
    asyncio_marks: list[ast.expr] = []
    for decorator in test.decorator_list:
        if _is_asyncio_mark(decorator, runtime):
            asyncio_marks.append(decorator)
        elif (
            is_method
            and isinstance(decorator, ast.Name)
            and decorator.id == "staticmethod"
            and runtime.builtin(decorator)
        ):
            continue
        elif not _is_plain_mark(decorator, context, runtime):
            return []
    if not asyncio_marks or not all(_is_noop_asyncio_mark(mark) for mark in asyncio_marks):
        return []
    owner = context.parents.get(test)
    while isinstance(owner, ast.ClassDef):
        if not _enclosing_class_allows_mark(owner, context, runtime):
            return []
        owner = context.parents.get(owner)
    return asyncio_marks


def _enclosing_class_allows_mark(owner: ast.ClassDef, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    if (
        not _class_shape_allows_mark(owner)
        or _has_attr_reference(owner.name, "__test__", context)
        or _class_is_subclassed(owner, context)
    ):
        return False
    return _class_marks_are_plain(owner, context, runtime) and all(
        _is_plain_mark(decorator, context, runtime) for decorator in owner.decorator_list
    )


def _class_shape_allows_mark(owner: ast.ClassDef) -> bool:
    return not (owner.bases or owner.keywords or _module_opts_out(owner.body) or _class_defines_constructor(owner.body))


def _has_attr_reference(name: str, attr: str, context: PythonFileContext) -> bool:
    return any(
        node.attr == attr
        and (
            (isinstance(node.value, ast.Name) and node.value.id == name)
            or (isinstance(node.value, ast.Attribute) and node.value.attr == name)
        )
        for node in context.nodes(ast.Attribute)
    )


def _class_is_subclassed(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    if context.tree is not None and _tree_subclasses_names(context.tree, frozenset({owner.name}), exclude=owner):
        return True
    return _other_files_subclass_class(owner.name, context)


def _tree_subclasses_names(tree: ast.AST, target_names: frozenset[str], *, exclude: ast.ClassDef | None) -> bool:
    expanded = _expand_class_aliases(tree, target_names)
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(bases=bases) if node is not exclude:
                if any(_expr_mentions_any_name(base, expanded) for base in bases):
                    return True
            case ast.Call(func=ast.Name(id="type"), args=args) if len(args) == _TYPE_SUBCLASS_ARGS_COUNT:
                if _expr_mentions_any_name(args[1], expanded):
                    return True
            case _:
                pass
    return False


def _expand_class_aliases(tree: ast.AST, target_names: frozenset[str]) -> frozenset[str]:
    names = set(target_names)
    changed = True
    while changed:
        changed = False
        for node in walk_ast(tree):
            match node:
                case ast.Assign(targets=targets, value=value) if _expr_mentions_any_name(value, names):
                    changed = _record_tainted_targets(targets, names) or changed
                case ast.AnnAssign(target=target, value=ast.expr() as value) if _expr_mentions_any_name(value, names):
                    changed = _record_tainted_targets((target,), names) or changed
                case _:
                    pass
    return frozenset(names)


def _expr_mentions_any_name(expr: ast.AST, target_names: frozenset[str] | set[str]) -> bool:
    return any(
        (isinstance(child, ast.Name) and child.id in target_names)
        or (isinstance(child, ast.Attribute) and child.attr in target_names)
        for child in walk_ast(expr)
    )


def _other_files_subclass_class(class_name: str, context: PythonFileContext) -> bool:
    origin = context.path.absolute()
    checked: set[Path] = {origin}
    config = context.session.pytest_config.nearest(context.path)
    scan_root = config.directory if config is not None else origin.parent
    return _dir_files_subclass_class(scan_root, class_name, checked) or _project_units_subclass_class(
        context, class_name, checked
    )


def _dir_files_subclass_class(base_dir: Path, class_name: str, checked: set[Path]) -> bool:
    if not base_dir.is_dir():
        return False
    for current, dirnames, filenames in base_dir.walk():
        dirnames[:] = [name for name in dirnames if name not in _SKIP_SCAN_DIRS and not name.startswith(".")]
        for filename in filenames:
            if not filename.endswith(".py"):
                continue
            resolved = (current / filename).absolute()
            if resolved in checked:
                continue
            checked.add(resolved)
            if _file_subclasses_name(resolved, class_name):
                return True
    return False


def _project_units_subclass_class(context: PythonFileContext, class_name: str, checked: set[Path]) -> bool:
    if context.session.project is None:
        return False
    for unit in context.session.project.source_units:
        resolved = unit.path.absolute()
        if resolved in checked:
            continue
        checked.add(resolved)
        if (
            class_name in unit.prefilter_text
            and unit.tree is not None
            and _tree_subclasses_names(unit.tree, _imported_aliases_for(unit.tree, class_name), exclude=None)
        ):
            return True
    return False


def _file_subclasses_name(path: Path, class_name: str) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError, UnicodeError:
        return False
    if class_name not in text or (tree := _parse_module_file(path)) is None:
        return False
    return _tree_subclasses_names(tree, _imported_aliases_for(tree, class_name), exclude=None)


def _imported_aliases_for(tree: ast.Module, class_name: str) -> frozenset[str]:
    names = {class_name}
    for node in walk_ast(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == class_name and alias.asname is not None:
                    names.add(alias.asname)
    return frozenset(names)


def _class_defines_constructor(statements: Sequence[ast.stmt]) -> bool:
    return any(
        isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef) and statement.name in {"__init__", "__new__"}
        for statement in statements
    )


def _is_asyncio_mark(node: ast.expr, runtime: RuntimeNames) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    return runtime.imported_qualified(target) == _MARK


def _is_noop_asyncio_mark(node: ast.expr) -> bool:
    match node:
        case ast.Attribute() | ast.Name():
            return True
        case ast.Call(args=[], keywords=keywords):
            seen: set[str] = set()
            for kw in keywords:
                if (
                    kw.arg not in _NOOP_ASYNCIO_KWARGS
                    or kw.arg in seen
                    or not (isinstance(kw.value, ast.Constant) and kw.value.value is None)
                ):
                    return False
                seen.add(kw.arg)
            return True
        case _:
            return False


def _is_plain_mark(node: ast.expr, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    target = node.func if isinstance(node, ast.Call) else node
    name = runtime.imported_qualified(target)
    if name is None or not name.startswith("pytest.mark."):
        return False
    if name == _MARK:
        return _is_noop_asyncio_mark(node)
    if name in _EXCLUDED_MARK_QUALIFIED or (
        name == "pytest.mark.parametrize" and not _parametrize_is_safe(node, context, runtime)
    ):
        return False
    return not _decorator_may_attach_async_mark(node, runtime)


def _parametrize_is_safe(node: ast.expr, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    if (
        not isinstance(node, ast.Call)
        or any(isinstance(arg, ast.Starred) for arg in node.args)
        or any(kw.arg is None for kw in node.keywords)
    ):
        return False
    argvalues = (
        node.args[1]
        if len(node.args) >= _PARAMETRIZE_ARGVALUES_COUNT
        else next((kw.value for kw in node.keywords if kw.arg == "argvalues"), None)
    )
    return argvalues is not None and _parametrize_argvalues_are_safe(argvalues, context, runtime)


def _parametrize_argvalues_are_safe(argvalues: ast.expr, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    match argvalues:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return all(
                not isinstance(item, ast.Starred) and _parametrize_item_is_safe(item, context, runtime)
                for item in items
            )
        case ast.Call(func=ast.Name(id="range") as func):
            return runtime.builtin(func)
        case _:
            return False


def _parametrize_item_is_safe(item: ast.expr, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    match item:
        case ast.Constant() | ast.Tuple() | ast.List() | ast.Dict() | ast.Set() | ast.JoinedStr() | ast.Lambda():
            return True
        case ast.UnaryOp() | ast.BinOp():
            return _is_constant_expr(item)
        case ast.Call(func=func, keywords=keywords):
            if runtime.imported_qualified(func) == "pytest.param":
                return all(
                    kw.arg is not None and (kw.arg != "marks" or _marks_expr_is_safe(kw.value, runtime))
                    for kw in keywords
                )
            return isinstance(func, ast.Name) and func.id in _SAFE_PARAM_BUILTINS and runtime.builtin(func)
        case ast.Name(id=name):
            return _is_local_plain_callable(name, context)
        case _:
            return False


def _is_constant_expr(node: ast.expr) -> bool:
    match node:
        case ast.Constant():
            return True
        case ast.UnaryOp(operand=operand):
            return _is_constant_expr(operand)
        case ast.BinOp(left=left, right=right):
            return _is_constant_expr(left) and _is_constant_expr(right)
        case _:
            return False


def _is_local_plain_callable(name: str, context: PythonFileContext) -> bool:
    if context.tree is None:
        return False
    declarations = context.binding_inventory.bindings.get(context.tree, {}).get(name, ())
    if len(declarations) != 1:
        return False
    declaration = declarations[0]
    if (
        not isinstance(declaration, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        or declaration.decorator_list
        or (isinstance(declaration, ast.ClassDef) and (declaration.bases or declaration.keywords))
    ):
        return False
    return not any(name in node.names for node in context.nodes(ast.Global))


def _decorator_may_attach_async_mark(decorator: ast.expr, runtime: RuntimeNames) -> bool:
    return any(
        _node_names_excluded_mark(child, runtime)
        or (isinstance(child, ast.keyword) and child.arg is None)
        or (isinstance(child, ast.keyword) and child.arg == "marks" and not _marks_expr_is_safe(child.value, runtime))
        for child in walk_ast(decorator)
    )


def _node_names_excluded_mark(node: ast.AST, runtime: RuntimeNames) -> bool:
    if isinstance(node, ast.Attribute | ast.Name) and (runtime.imported_qualified(node) in _EXCLUDED_MARK_QUALIFIED):
        return True
    return isinstance(node, ast.Attribute) and node.attr in _EXCLUDED_ASYNC_MARKS


def _marks_expr_is_safe(node: ast.expr, runtime: RuntimeNames) -> bool:
    match node:
        case ast.List(elts=items) | ast.Tuple(elts=items):
            return all(_marks_expr_is_safe(item, runtime) for item in items)
        case _:
            target = node.func if isinstance(node, ast.Call) else node
            name = runtime.imported_qualified(target)
            return name is not None and name.startswith("pytest.mark.") and name not in _EXCLUDED_MARK_QUALIFIED


def _class_marks_are_plain(cls: ast.ClassDef, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    for statement in cls.body:
        marks = _pytestmark_assignment_values(statement)
        if marks is not None and not all(_is_plain_mark(mark, context, runtime) for mark in marks):
            return False
    return True


def _pytestmark_assignment_values(statement: ast.stmt) -> list[ast.expr] | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Name(id="pytestmark")], value=ast.List(elts=marks) | ast.Tuple(elts=marks))
            | ast.AnnAssign(target=ast.Name(id="pytestmark"), value=ast.List(elts=marks) | ast.Tuple(elts=marks))
        ):
            return marks
        case (
            ast.Assign(targets=[ast.Name(id="pytestmark")], value=mark)
            | ast.AnnAssign(target=ast.Name(id="pytestmark"), value=ast.expr() as mark)
        ):
            return [mark]
        case _:
            return None


def _is_class_body_pytestmark_stmt(statement: ast.AST | None, context: PythonFileContext) -> bool:
    if not isinstance(statement, ast.stmt) or _pytestmark_assignment_values(statement) is None:
        return False
    owner = context.parents.get(statement)
    return isinstance(owner, ast.ClassDef) and statement in owner.body


def _module_marks_are_plain(context: PythonFileContext, runtime: RuntimeNames) -> bool:
    if context.has_wildcard_import or _has_scoped_mark(context, runtime):
        return False
    if "pytestmark" not in context.symbol_source:
        return True
    if _imports_or_reads_pytestmark_attr(context):
        return False
    return all(_module_pytestmark_name_is_plain(name, context, runtime) for name in context.nodes(ast.Name))


def _imports_or_reads_pytestmark_attr(context: PythonFileContext) -> bool:
    return any(
        isinstance(decl, ast.alias)
        for scope_bindings in context.binding_inventory.bindings.values()
        for decl in scope_bindings.get("pytestmark", ())
    ) or any(node.attr == "pytestmark" for node in context.nodes(ast.Attribute))


def _module_pytestmark_name_is_plain(name: ast.Name, context: PythonFileContext, runtime: RuntimeNames) -> bool:
    if name.id != "pytestmark":
        return True
    parent = context.parents.get(name)
    if _is_class_body_pytestmark_stmt(parent, context):
        return True
    if (
        not isinstance(parent, ast.stmt)
        or context.tree is None
        or parent not in context.tree.body
        or (marks := _pytestmark_assignment_values(parent)) is None
    ):
        return False
    return all(_is_plain_mark(mark, context, runtime) for mark in marks)


def _has_scoped_mark(context: PythonFileContext, runtime: RuntimeNames) -> bool:
    for call in context.nodes(ast.Call):
        if _is_asyncio_mark(call, runtime) and not _is_noop_asyncio_mark(call):
            if not _is_locally_scoped_asyncio_mark(call, context):
                return True
        elif runtime.imported_qualified(call.func) == "pytest.param" and any(
            (kw.arg is None) or (kw.arg == "marks" and not _marks_expr_is_safe(kw.value, runtime))
            for kw in call.keywords
        ):
            return True
    return False


def _is_locally_scoped_asyncio_mark(call: ast.Call, context: PythonFileContext) -> bool:
    parent = context.parents.get(call)
    if (
        isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and call in parent.decorator_list
    ) or _is_class_body_pytestmark_stmt(parent, context):
        return True
    if isinstance(parent, ast.List | ast.Tuple):
        return _is_class_body_pytestmark_stmt(context.parents.get(parent), context)
    return False


@dataclass(frozen=True, slots=True)
class _ResolvedCallableKey:
    path: Path
    symbol: str


@dataclass(slots=True)
class _SuiteAnalysis:
    visited: set[Path]
    analyzers: list[_ModuleAnalyzer]
    analyzer_by_path: dict[Path, _ModuleAnalyzer]
    visited_callables: set[_ResolvedCallableKey]
    collecting: bool = True


def _runs_in_auto_mode(context: PythonFileContext, tree: ast.Module) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    if config is None or not config.asyncio_auto or config.has_unparsed_addopts:
        return False
    suite = _SuiteAnalysis(visited=set(), analyzers=[], analyzer_by_path={}, visited_callables=set())
    config_origin = config.directory / "pyproject.toml"
    for plugin_name in config.addopts_plugins:
        if not _resolved_plugin_keeps_marks(config_origin, plugin_name, context, config, suite):
            return False
    ancestor_dirs: list[Path] = []
    for directory in list(context.path.absolute().parents)[:_MAX_ANCESTORS]:
        ancestor_dirs.append(directory)
        if directory == config.directory:
            break
    for directory in reversed(ancestor_dirs):
        if not _keeps_marks(directory / "conftest.py", context, config, suite):
            return False
    if not _module_and_plugins_keep_marks(context.path.absolute(), tree, context, config, suite, is_conftest=False):
        return False
    suite.collecting = False
    request_fixtures = _request_carrying_fixtures(
        [entry for analyzer in suite.analyzers for entry in analyzer.fixture_entries()],
        [alias for analyzer in suite.analyzers for alias in analyzer.fixture_import_aliases()],
    )
    if request_fixtures is None:
        return False
    return not any(analyzer.has_unsafe_request_consumers(request_fixtures) for analyzer in tuple(suite.analyzers))


def _resolved_plugin_keeps_marks(
    origin_path: Path, plugin_name: str, context: PythonFileContext, config: PytestConfig, suite: _SuiteAnalysis
) -> bool:
    resolved = _resolve_plugin_module(origin_path, plugin_name, context, config)
    if resolved is None or resolved.tree is None:
        return False
    if resolved.path in suite.visited:
        return True
    suite.visited.add(resolved.path)
    return _module_and_plugins_keep_marks(resolved.path, resolved.tree, context, config, suite, is_conftest=True)


def _keeps_marks(conftest: Path, context: PythonFileContext, config: PytestConfig, suite: _SuiteAnalysis) -> bool:
    if not conftest.is_file():
        return True
    resolved_path = conftest.absolute()
    if resolved_path in suite.visited:
        return True
    if (tree := _parse_module_file(conftest)) is None:
        return False
    suite.visited.add(resolved_path)
    return _module_and_plugins_keep_marks(resolved_path, tree, context, config, suite, is_conftest=True)


def _module_and_plugins_keep_marks(
    origin_path: Path,
    tree: ast.Module,
    context: PythonFileContext,
    config: PytestConfig,
    suite: _SuiteAnalysis,
    *,
    is_conftest: bool,
) -> bool:
    def _resolve_import(module_name: str | None, level: int) -> _ResolvedPlugin | None:
        return _resolve_import_module(origin_path, module_name, level, context, config)

    def _resolve_from(base_path: Path, module_name: str | None, level: int) -> _ResolvedPlugin | None:
        return _resolve_import_module(base_path, module_name, level, context, config)

    def _check_resolved(resolved: _ResolvedPlugin) -> bool:
        if resolved.tree is None:
            return False
        if resolved.path in suite.visited:
            return True
        suite.visited.add(resolved.path)
        return _module_and_plugins_keep_marks(resolved.path, resolved.tree, context, config, suite, is_conftest=True)

    def _check_resolved_callable(resolved: _ResolvedPlugin, symbol: str | None) -> bool:
        if not _check_resolved(resolved):
            return False
        if symbol is None:
            return True
        key = _ResolvedCallableKey(resolved.path, symbol)
        if key in suite.visited_callables:
            return True
        if len(suite.visited_callables) >= _MAX_CALL_DEPTH:
            return False
        suite.visited_callables.add(key)
        if (target := suite.analyzer_by_path.get(resolved.path)) is None:
            return False
        return target.exported_symbol_is_safe(symbol)

    analyzer = _ModuleAnalyzer(
        tree,
        is_conftest=is_conftest,
        resolve_import=_resolve_import,
        resolve_from=_resolve_from,
        check_resolved=_check_resolved,
        check_resolved_callable=_check_resolved_callable,
    )
    suite.analyzer_by_path[origin_path] = analyzer
    if analyzer.has_unsafe_module_or_hooks() or (plugins := _declared_pytest_plugins(tree)) is None:
        return False
    if suite.collecting:
        suite.analyzers.append(analyzer)
    else:
        local_request_fixtures = _request_carrying_fixtures(
            analyzer.fixture_entries(), analyzer.fixture_import_aliases()
        )
        if local_request_fixtures is None or analyzer.has_unsafe_request_consumers(local_request_fixtures):
            return False
    return all(
        _resolved_plugin_keeps_marks(origin_path, plugin_name, context, config, suite) for plugin_name in plugins
    )


def _declared_pytest_plugins(tree: ast.Module) -> tuple[str, ...] | None:
    parents = _parent_map(tree)
    found: list[str] = []
    for node in walk_ast(tree):
        match node:
            case ast.alias(name=name, asname=asname) if (asname or name.split(".", 1)[0]) == "pytest_plugins":
                return None
            case ast.Attribute(attr="pytest_plugins"):
                return None
            case ast.Name(id="pytest_plugins"):
                parent = parents.get(node)
                if (
                    not isinstance(parent, ast.stmt)
                    or parent not in tree.body
                    or (names := _literal_plugin_names(parent)) is None
                ):
                    return None
                found.extend(names)
            case _:
                pass
    return tuple(found)


def _literal_plugin_names(statement: ast.stmt) -> tuple[str, ...] | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id="pytest_plugins")], value=value):
            pass
        case ast.AnnAssign(target=ast.Name(id="pytest_plugins"), value=ast.expr() as value):
            pass
        case _:
            return None
    match value:
        case ast.Constant(value=str(text)) if text:
            return (text,)
        case ast.List(elts=items) | ast.Tuple(elts=items):
            names: list[str] = []
            for item in items:
                if not isinstance(item, ast.Constant) or not isinstance(item.value, str) or not item.value:
                    return None
                names.append(item.value)
            return tuple(names)
        case _:
            return None


def _resolve_import_module(
    origin_path: Path, module_name: str | None, level: int, context: PythonFileContext, config: PytestConfig
) -> _ResolvedPlugin | None:
    if level > 0:
        base = origin_path.parent
        for _ in range(level - 1):
            base = base.parent
        if not module_name:
            return None
        parts = module_name.split(".")
        if any(not part.isidentifier() for part in parts):
            return None
        target = base.joinpath(*parts)
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return _ResolvedPlugin(candidate.absolute(), _parse_module_file(candidate))
        return None
    if not module_name:
        return None
    return _resolve_plugin_module(origin_path, module_name, context, config)


def _resolve_plugin_module(
    origin_path: Path, module_name: str, context: PythonFileContext, config: PytestConfig
) -> _ResolvedPlugin | None:
    if context.session.project is not None and (unit := context.session.project.source_unit(module_name)) is not None:
        return _ResolvedPlugin(unit.path.absolute(), unit.tree)
    resolved = context.session.local_source.resolve_module(
        origin_path, module_name, 0, facts=context.session.first_party
    )
    if resolved is not None:
        loaded = context.session.local_source.read_module(resolved)
        return _ResolvedPlugin(resolved.absolute(), None if loaded is None else loaded.tree)
    parts = module_name.split(".")
    if any(not part.isidentifier() for part in parts):
        return None
    roots = [
        origin_path.parent,
        config.directory,
        config.directory / "src",
        *((config.directory / entry).resolve() for entry in config.pythonpath),
        *_uv_workspace_and_source_dirs(config.directory),
    ]
    for root in roots:
        target = root.joinpath(*parts)
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return _ResolvedPlugin(candidate.absolute(), _parse_module_file(candidate))
    return None


def _uv_workspace_and_source_dirs(config_directory: Path) -> list[Path]:
    pyproject = config_directory / "pyproject.toml"
    if not pyproject.is_file():
        return []
    try:
        document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return []
    tool = document.get("tool")
    uv_table = tool.get("uv") if is_object_mapping(tool) else None
    if not is_object_mapping(uv_table):
        return []
    dirs: list[Path] = []
    _append_uv_workspace_dirs(config_directory, uv_table.get("workspace"), dirs)
    _append_uv_source_dirs(config_directory, uv_table.get("sources"), dirs)
    return dirs


def _append_uv_workspace_dirs(config_directory: Path, workspace: object, dirs: list[Path]) -> None:
    members = workspace.get("members") if is_object_mapping(workspace) else None
    if not _is_object_list(members):
        return
    for member in members:
        if isinstance(member, str) and not any(ch in member for ch in "*?["):
            _append_package_dir(config_directory / member, dirs)


def _append_uv_source_dirs(config_directory: Path, sources: object, dirs: list[Path]) -> None:
    if not is_object_mapping(sources):
        return
    for raw_entry in sources.values():
        entries = raw_entry if _is_object_list(raw_entry) else [raw_entry]
        for entry in entries:
            if is_object_mapping(entry) and isinstance(raw_path := entry.get("path"), str) and raw_path:
                _append_package_dir((config_directory / raw_path).resolve(), dirs)


def _append_package_dir(package_dir: Path, dirs: list[Path]) -> None:
    if package_dir.is_dir():
        dirs.append(package_dir)
        src_dir = package_dir / "src"
        if src_dir.is_dir():
            dirs.append(src_dir)


def _is_object_list(value: object) -> TypeIs[list[object]]:
    return isinstance(value, list)


def _parse_module_file(path: Path) -> ast.Module | None:
    try:
        with catch_warnings():
            simplefilter("ignore", SyntaxWarning)
            return ast.parse(path.read_text(encoding="utf-8"))
    except OSError, UnicodeError, SyntaxError, MemoryError, RecursionError:
        return None


def _parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    parents: dict[ast.AST, ast.AST] = {}
    for node in walk_ast(tree):
        for child in iter_children(node):
            parents[child] = node
    return parents


@dataclass(frozen=True, slots=True)
class _ImportBinding:
    module: str | None
    level: int
    name: str
    qualified: str
    from_import: bool = False


@dataclass(frozen=True, slots=True)
class _FunctionLocalBindings:
    safe_mark_vars: frozenset[str]
    safe_plugin_vars: frozenset[str]
    safe_container_vars: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class _ClassTaintContext:
    self_name: str
    own_methods: frozenset[str]
    tainted_self_attrs: frozenset[str]


@dataclass(frozen=True, slots=True)
class _CallKey:
    name: str
    tainted: frozenset[str]


@dataclass(frozen=True, slots=True)
class _TaintTransfer:
    targets: tuple[ast.AST, ...]
    source: ast.expr


@dataclass(frozen=True, slots=True)
class _TestClassScope:
    methods: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]
    fixtures: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]
    tests: tuple[ast.FunctionDef | ast.AsyncFunctionDef, ...]
    body_stmts: tuple[ast.stmt, ...]


@dataclass(frozen=True, slots=True)
class _XunitHook:
    fn: ast.FunctionDef | ast.AsyncFunctionDef
    exclude_self: bool


@dataclass(frozen=True, slots=True)
class _FixtureAliasLink:
    original: str
    alias: str


@dataclass(frozen=True, slots=True)
class _FixtureEntry:
    fn: ast.FunctionDef | ast.AsyncFunctionDef
    exposed_names: frozenset[str]
    has_dynamic_name: bool = False


@dataclass(frozen=True, slots=True)
class _ExtractedCallStmt:
    call: ast.Call
    bound_names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ReexportKey:
    path: Path
    name: str


@dataclass(slots=True)
class _LocalBindingCandidates:
    marks: dict[str, bool]
    plugins: dict[str, bool]
    containers: dict[str, bool]


@dataclass(slots=True)
class _ModuleIndexState:
    counts: dict[str, int]
    used_names: frozenset[str]
    candidates_func: dict[str, ast.FunctionDef | ast.AsyncFunctionDef]
    candidates_cls: dict[str, ast.ClassDef]
    safe_mark_candidates: set[str]
    safe_container_candidates: set[str]
    str_const_candidates: dict[str, str]


@dataclass(frozen=True, slots=True)
class _BodyContext:
    tainted: frozenset[str]
    bindings: _FunctionLocalBindings
    visited_funcs: _VisitedFuncs
    fixture_mode: bool = False
    class_ctx: _ClassTaintContext | None = None
    allow_loop_factory_dict: bool = False
    module_escape_vars: frozenset[str] = frozenset()


type _VisitedFuncs = frozenset[_CallKey]


class _ModuleAnalyzer:
    def __init__(
        self,
        tree: ast.Module,
        *,
        is_conftest: bool,
        resolve_import: Callable[[str | None, int], _ResolvedPlugin | None],
        resolve_from: Callable[[Path, str | None, int], _ResolvedPlugin | None],
        check_resolved: Callable[[_ResolvedPlugin], bool],
        check_resolved_callable: Callable[[_ResolvedPlugin, str | None], bool],
    ) -> None:
        self._tree = tree
        self._is_conftest = is_conftest
        self._resolve_import = resolve_import
        self._resolve_from = resolve_from
        self._check_resolved = check_resolved
        self._check_resolved_callable = check_resolved_callable
        self._parents = _parent_map(tree)
        self._import_index = ImportIndex.from_tree(tree)
        self._imports: dict[str, _ImportBinding] = {}
        self._dotted_imports: dict[str, _ImportBinding] = {}
        self._fixture_aliases: set[str] = set()
        self._local_funcs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self._local_container_funcs: frozenset[str] = frozenset()
        self._local_classes: dict[str, ast.ClassDef] = {}
        self._module_vars: set[str] = set()
        self._module_safe_mark_vars: frozenset[str] = frozenset()
        self._module_safe_container_vars: frozenset[str] = frozenset()
        self._module_str_constants: dict[str, str] = {}
        self._unused_from_imports: list[_ImportBinding] = []
        self._func_bindings_cache: dict[ast.FunctionDef | ast.AsyncFunctionDef, _FunctionLocalBindings] = {}
        self._checked_classes: set[str] = set()
        self.fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self._fixture_extra_names: dict[ast.FunctionDef | ast.AsyncFunctionDef, set[str]] = {}
        self._dynamic_name_fixtures: set[ast.FunctionDef | ast.AsyncFunctionDef] = set()
        self._factory_nested_fixtures: dict[str, list[ast.FunctionDef | ast.AsyncFunctionDef]] = {}
        self._test_funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self._other_funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        self._top_level_stmts: list[ast.stmt] = []
        self._class_body_stmts: list[ast.stmt] = []
        self._test_symbol_names: set[str] = set()
        self._xunit_hooks: list[_XunitHook] = []
        self._test_classes: list[_TestClassScope] = []
        self._index_module()

    def _index_module(self) -> None:
        state = _ModuleIndexState(
            counts={},
            used_names=_runtime_loaded_names(self._tree.body),
            candidates_func={},
            candidates_cls={},
            safe_mark_candidates=set(),
            safe_container_candidates=set(),
            str_const_candidates={},
        )
        for stmt in _iter_runtime_statements(self._tree.body):
            self._index_statement(stmt, state)
        self._finalize_local_definitions(state)

    def _index_statement(self, stmt: ast.stmt, state: _ModuleIndexState) -> None:
        match stmt:
            case ast.Import():
                self._record_import(stmt, state.counts)
            case ast.ImportFrom(module=module) if module != "__future__":
                self._record_import_from(stmt, state.counts, state.used_names)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                state.counts[name] = state.counts.get(name, 0) + 1
                state.candidates_func[name] = stmt
            case ast.ClassDef(name=name):
                state.counts[name] = state.counts.get(name, 0) + 1
                state.candidates_cls[name] = stmt
                self._module_vars.add(name)
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                self._record_module_var_binding(name, value, state)
            case ast.AnnAssign(target=ast.Name(id=name), value=value):
                self._record_module_var_binding(name, value, state)
            case _:
                for name in _statement_assigned_names(stmt):
                    state.counts[name] = state.counts.get(name, 0) + 1
                    self._module_vars.add(name)

    def _record_module_var_binding(self, name: str, value: ast.expr | None, state: _ModuleIndexState) -> None:
        state.counts[name] = state.counts.get(name, 0) + 1
        self._module_vars.add(name)
        if value is None:
            return
        if self._is_fixture_alias_expr(value):
            self._fixture_aliases.add(name)
        if _is_safe_pytest_mark_expr(value):
            state.safe_mark_candidates.add(name)
        if _is_safe_container_expr(value, frozenset()):
            state.safe_container_candidates.add(name)
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            state.str_const_candidates[name] = value.value

    def _is_fixture_alias_expr(self, expr: ast.expr) -> bool:
        if self._is_fixture_target(expr):
            return True
        if not isinstance(expr, ast.Call):
            return False
        if self._is_fixture_target(expr.func) and (not expr.args or isinstance(expr.args[0], ast.Constant)):
            return True
        return (
            self._qualified_name(expr.func) == "functools.partial"
            and bool(expr.args)
            and self._is_fixture_target(expr.args[0])
        )

    def _record_import(self, stmt: ast.Import, counts: dict[str, int]) -> None:
        for alias in stmt.names:
            bound = alias.asname or alias.name.split(".", 1)[0]
            counts[bound] = counts.get(bound, 0) + 1
            binding = _ImportBinding(alias.name, 0, alias.name, alias.name, from_import=False)
            self._imports.setdefault(bound, binding)
            if alias.asname is None:
                self._dotted_imports[alias.name] = binding
            else:
                self._imports[bound] = binding

    def _record_import_from(self, stmt: ast.ImportFrom, counts: dict[str, int], used_names: frozenset[str]) -> None:
        for alias in stmt.names:
            if alias.name == "*":
                continue
            bound = alias.asname or alias.name
            counts[bound] = counts.get(bound, 0) + 1
            qualified = f"{stmt.module}.{alias.name}" if stmt.module else alias.name
            binding = _ImportBinding(stmt.module, stmt.level, alias.name, qualified, from_import=True)
            self._imports[bound] = binding
            if bound not in used_names:
                self._unused_from_imports.append(binding)

    def _finalize_local_definitions(self, state: _ModuleIndexState) -> None:
        self._local_funcs = {
            name: fn
            for name, fn in state.candidates_func.items()
            if state.counts.get(name) == 1 and all(self._is_safe_local_func_decorator(dec) for dec in fn.decorator_list)
        }
        self._local_container_funcs = frozenset(
            name for name, fn in self._local_funcs.items() if _function_returns_safe_container(fn)
        )
        self._local_classes = {
            name: cls
            for name, cls in state.candidates_cls.items()
            if state.counts.get(name) == 1 and not cls.bases and not cls.keywords and not cls.decorator_list
        }
        self._finalize_module_constants(state)
        self._discover_fixture_helper_aliases(state.candidates_func)

    def _finalize_module_constants(self, state: _ModuleIndexState) -> None:
        mutated_globals = {name for node in walk_ast(self._tree) if isinstance(node, ast.Global) for name in node.names}
        self._module_safe_mark_vars = frozenset(
            name for name in state.safe_mark_candidates if state.counts.get(name) == 1 and name not in mutated_globals
        )
        self._module_safe_container_vars = frozenset(
            name
            for name in state.safe_container_candidates
            if state.counts.get(name) == 1 and name not in mutated_globals
        )
        self._module_str_constants = {
            name: val
            for name, val in state.str_const_candidates.items()
            if state.counts.get(name) == 1 and name not in mutated_globals
        }

    def _discover_fixture_helper_aliases(
        self, candidates_func: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef]
    ) -> None:
        changed = True
        while changed:
            changed = False
            for name, fn in candidates_func.items():
                if name in self._fixture_aliases:
                    continue
                if _function_wraps_or_defines_fixture(fn, self._is_fixture_target):
                    self._fixture_aliases.add(name)
                    changed = True

    def fixture_entries(self) -> list[_FixtureEntry]:
        entries: list[_FixtureEntry] = []
        for fn in self.fixtures:
            resolved_name = _resolve_fixture_name(fn, self._module_str_constants)
            extra = self._fixture_extra_names.get(fn, ())
            exposed = frozenset({*(() if resolved_name is None else (resolved_name,)), *extra})
            entries.append(
                _FixtureEntry(fn, exposed, has_dynamic_name=resolved_name is None or fn in self._dynamic_name_fixtures)
            )
        return entries

    def fixture_import_aliases(self) -> list[_FixtureAliasLink]:
        links = [
            _FixtureAliasLink(binding.name, bound)
            for bound, binding in self._imports.items()
            if binding.from_import and bound != binding.name
        ]
        for stmt in _iter_runtime_statements(self._tree.body):
            match stmt:
                case (
                    ast.Assign(targets=[ast.Name(id=alias)], value=ast.Attribute(attr=orig))
                    | ast.AnnAssign(target=ast.Name(id=alias), value=ast.Attribute(attr=orig))
                ) if alias != orig:
                    links.append(_FixtureAliasLink(orig, alias))
                case (
                    ast.Assign(targets=[ast.Name(id=alias)], value=ast.Name(id=orig))
                    | ast.AnnAssign(target=ast.Name(id=alias), value=ast.Name(id=orig))
                ) if alias != orig:
                    links.append(_FixtureAliasLink(orig, alias))
                case _:
                    pass
        return links

    def exported_symbol_is_safe(self, symbol_name: str) -> bool:
        if (target_fn := self._local_funcs.get(symbol_name)) is not None:
            tainted = _function_param_names(target_fn, exclude_self=False)
            return not self._function_body_is_unsafe(
                target_fn,
                tainted,
                frozenset({_CallKey(symbol_name, tainted)}),
                fixture_mode=False,
            )
        if (target_cls := self._local_classes.get(symbol_name)) is not None:
            return not self._local_class_is_unsafe(target_cls, frozenset())
        if (reexport := self._imports.get(symbol_name)) is not None:
            return self._is_safe_stdlib_binding(reexport) or self._resolved_binding_is_safe(
                reexport, called_symbol=reexport.name if reexport.from_import else None
            )
        return False

    def has_unsafe_module_or_hooks(self) -> bool:
        return (
            any(self._node_is_unsafe(node) for node in walk_ast(self._tree))
            or (self._is_conftest and self._has_unsafe_unused_from_import())
            or any(self._collect_or_flag_statement(stmt) for stmt in _iter_runtime_statements(self._tree.body))
            or self._has_unsafe_imported_fixtures()
        )

    def has_unsafe_request_consumers(self, request_fixtures: frozenset[str]) -> bool:
        return (
            any(self._request_consumer_is_unsafe(fn, request_fixtures) for fn in (*self.fixtures, *self._test_funcs))
            or any(self._xunit_hook_is_unsafe(hook.fn, exclude_self=hook.exclude_self) for hook in self._xunit_hooks)
            or any(self._test_class_is_unsafe(scope, request_fixtures) for scope in self._test_classes)
            or self._has_unsafe_test_symbol_consumers()
        )

    def _has_unsafe_test_symbol_consumers(self) -> bool:
        if self._is_conftest or not self._test_symbol_names:
            return False
        if any(self._other_func_consumes_test_symbol(fn) for fn in self._other_funcs) or any(
            isinstance(stmt, ast.Assign | ast.AnnAssign)
            and stmt.value is not None
            and bool(_loaded_names_in(stmt.value) & self._test_symbol_names)
            for stmt in self._class_body_stmts
        ):
            return True
        module_tainted = frozenset(self._test_symbol_names)
        bindings = self._local_bindings_for(None)
        return any(
            (_loaded_names_in(stmt) & self._test_symbol_names)
            and self._nodes_are_unsafe(
                (stmt,),
                _BodyContext(module_tainted, bindings, frozenset(), fixture_mode=True),
            )
            for stmt in (*self._top_level_stmts, *self._class_body_stmts)
        )

    def _other_func_consumes_test_symbol(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        loaded = _loaded_names_in(fn) & self._test_symbol_names
        return bool(loaded) and self._function_body_is_unsafe(
            fn,
            frozenset(loaded),
            frozenset({_CallKey(fn.name, frozenset(loaded))}),
            fixture_mode=True,
        )

    def _has_unsafe_unused_from_import(self) -> bool:
        return any(not self._resolved_binding_is_safe(binding) for binding in self._unused_from_imports)

    def _has_unsafe_imported_fixtures(self) -> bool:
        skip_roots = _SAFE_STDLIB_MODULES | {"typing", "pytest", "pytest_asyncio"}
        return any(
            self._imported_fixture_binding_is_unsafe(binding, skip_roots) for binding in self._imports.values()
        ) or any(
            self._attr_reexport_stmt_is_unsafe(stmt, skip_roots) for stmt in _iter_runtime_statements(self._tree.body)
        )

    def _attr_reexport_stmt_is_unsafe(self, stmt: ast.stmt, skip_roots: frozenset[str]) -> bool:
        if (
            (attr_value := _assigned_attribute_value(stmt)) is None
            or (binding := self._root_import_binding(attr_value.value)) is None
            or (binding.level == 0 and (binding.module or "").split(".", 1)[0] in skip_roots)
        ):
            return False
        resolved = self._resolve_import_binding_module(binding)
        return (
            resolved is not None
            and resolved.tree is not None
            and _resolved_module_defines_fixture(
                resolved,
                attr_value.attr,
                resolve_from=self._resolve_from,
                seen=set(),
                depth=0,
            )
            and not self._check_resolved(resolved)
        )

    def _resolve_import_binding_module(self, binding: _ImportBinding) -> _ResolvedPlugin | None:
        if binding.module is None:
            return self._resolve_import(binding.name, binding.level)
        if binding.from_import and (
            resolved := self._resolve_import(f"{binding.module}.{binding.name}", binding.level)
        ):
            return resolved
        return self._resolve_import(binding.module, binding.level)

    def _imported_fixture_binding_is_unsafe(self, binding: _ImportBinding, skip_roots: frozenset[str]) -> bool:
        if not binding.from_import or (binding.level == 0 and (binding.module or "").split(".", 1)[0] in skip_roots):
            return False
        resolved = self._resolve_import(binding.module or binding.name, binding.level)
        return (
            resolved is not None
            and resolved.tree is not None
            and _resolved_module_defines_fixture(
                resolved,
                binding.name,
                resolve_from=self._resolve_from,
                seen=set(),
                depth=0,
            )
            and not self._check_resolved(resolved)
        )

    def _resolved_binding_is_safe(self, binding: _ImportBinding, *, called_symbol: str | None = None) -> bool:
        if binding.module is None:
            return self._resolved_import_is_safe(binding.name, binding.level, called_symbol=called_symbol)
        if binding.from_import:
            submod_name = f"{binding.module}.{binding.name}"
            if (resolved := self._resolve_import(submod_name, binding.level)) is not None:
                return self._check_resolved_callable(resolved, called_symbol)
            parent_symbol = binding.name if called_symbol is not None else None
            return self._resolved_import_is_safe(binding.module, binding.level, called_symbol=parent_symbol)
        return self._resolved_import_is_safe(binding.module, binding.level, called_symbol=called_symbol)

    def _resolved_import_is_safe(
        self, module_name: str | None, level: int, *, called_symbol: str | None = None
    ) -> bool:
        if (resolved := self._resolve_import(module_name, level)) is None:
            return False
        return self._check_resolved_callable(resolved, called_symbol)

    def _is_fixture_target(self, expr: ast.expr) -> bool:
        if is_fixture_name(expr, imports=self._import_index) or (
            isinstance(expr, ast.Name) and expr.id in self._fixture_aliases
        ):
            return True
        return self._qualified_name(expr) in {"pytest.fixture", "pytest_asyncio.fixture"}

    def _collect_or_flag_statement(self, stmt: ast.stmt) -> bool:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return self._collect_function_statement(stmt)
            case ast.ClassDef() if not self._is_conftest:
                if stmt.name.startswith("Test"):
                    self._test_symbol_names.add(stmt.name)
                return self._collect_class_members(stmt)
            case ast.Assign() | ast.AnnAssign() | ast.Expr():
                if self._handle_fixture_registration_stmt(stmt):
                    return True
                if not self._is_conftest:
                    self._top_level_stmts.append(stmt)
            case _:
                pass
        return False

    def _collect_function_statement(self, stmt: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        if _is_pytest_hook_name(stmt.name) or self._has_hookimpl_decorator(stmt):
            return self._hook_function_is_unsafe(stmt)
        if any(self._is_fixture_decorator(dec) for dec in stmt.decorator_list):
            if any(not self._is_fixture_decorator(dec) for dec in stmt.decorator_list):
                return True
            self.fixtures.append(stmt)
        elif not self._is_conftest:
            self._record_non_fixture_function(stmt)
        return self._collect_nested_fixtures(stmt)

    def _record_non_fixture_function(self, stmt: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if stmt.name.startswith("test"):
            self._test_funcs.append(stmt)
            self._test_symbol_names.add(stmt.name)
        elif stmt.name in _XUNIT_MODULE_HOOKS:
            self._xunit_hooks.append(_XunitHook(stmt, exclude_self=False))
        else:
            self._other_funcs.append(stmt)

    def _collect_nested_fixtures(self, outer: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        outer_params = _function_param_names(outer, exclude_self=False)
        nested_fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        for node in walk_ast(outer):
            if node is not outer and self._inspect_nested_fixture_node(node, outer_params, nested_fixtures):
                return True
        if nested_fixtures:
            self._factory_nested_fixtures[outer.name] = nested_fixtures
        return False

    def _inspect_nested_fixture_node(
        self,
        node: ast.AST,
        outer_params: frozenset[str],
        nested_fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef],
    ) -> bool:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if any(
                self._is_fixture_decorator(dec) for dec in node.decorator_list
            ):
                if any(not self._is_fixture_decorator(dec) for dec in node.decorator_list):
                    return True
                self.fixtures.append(node)
                nested_fixtures.append(node)
                return False
            case ast.Call() if self._is_fixture_registration_call(node):
                return self._check_nested_fixture_registration(node, outer_params, nested_fixtures)
            case _:
                return False

    def _check_nested_fixture_registration(
        self,
        call: ast.Call,
        outer_params: frozenset[str],
        nested_fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef],
    ) -> bool:
        if not call.args or _has_starred_or_kwargs(call):
            return True
        wrapped = call.args[0]
        if isinstance(wrapped, ast.Name):
            if wrapped.id in outer_params:
                return False
            if (local_fn := self._local_funcs.get(wrapped.id)) is not None:
                self.fixtures.append(local_fn)
                nested_fixtures.append(local_fn)
                return False
        if (binding := self._root_import_binding(wrapped)) is not None:
            return not self._resolved_binding_is_safe(binding)
        return True

    def _handle_fixture_registration_stmt(self, stmt: ast.stmt) -> bool:
        if (extracted := _extract_call_stmt(stmt)) is None:
            return False
        if isinstance(extracted.call.func, ast.Name) and (
            nested := self._factory_nested_fixtures.get(extracted.call.func.id)
        ):
            self._attach_fixture_extra_names(nested, extracted.bound_names)
            return False
        if not self._is_fixture_registration_call(extracted.call):
            return False
        if not extracted.call.args or _has_starred_or_kwargs(extracted.call):
            return True
        return self._register_wrapped_fixture(extracted.call, extracted.call.args[0], extracted.bound_names)

    def _attach_fixture_extra_names(
        self, fixtures: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], bound_names: Sequence[str]
    ) -> None:
        if not bound_names:
            return
        for fixture_fn in fixtures:
            self._fixture_extra_names.setdefault(fixture_fn, set()).update(bound_names)

    def _register_wrapped_fixture(self, call: ast.Call, wrapped: ast.expr, bound_names: Sequence[str]) -> bool:
        if isinstance(wrapped, ast.Name) and (local_fn := self._local_funcs.get(wrapped.id)) is not None:
            self.fixtures.append(local_fn)
            self._attach_fixture_extra_names((local_fn,), bound_names)
            if isinstance(call.func, ast.Call):
                self._apply_outer_fixture_call_name(call.func, local_fn)
            return False
        if (binding := self._root_import_binding(wrapped)) is not None:
            return not self._resolved_binding_is_safe(
                binding, called_symbol=_called_symbol_for_binding(wrapped, binding)
            )
        return True

    def _apply_outer_fixture_call_name(self, outer_call: ast.Call, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        outer_name = _resolve_decorator_call_name(outer_call, self._module_str_constants)
        if outer_name is _DYNAMIC_NAME:
            self._dynamic_name_fixtures.add(fn)
        elif isinstance(outer_name, str):
            self._fixture_extra_names.setdefault(fn, set()).add(outer_name)

    def _is_fixture_registration_call(self, call: ast.Call) -> bool:
        if isinstance(call.func, ast.Call) and self._is_fixture_target(call.func.func):
            return True
        return self._is_fixture_target(call.func) and bool(call.args) and not isinstance(call.args[0], ast.Constant)

    def _collect_class_members(self, cls: ast.ClassDef) -> bool:
        methods: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        class_fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        class_tests: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        body_stmts: list[ast.stmt] = []
        for member in _iter_runtime_statements(cls.body):
            match member:
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    if self._record_class_method(cls.name, member, methods, class_fixtures, class_tests):
                        return True
                case ast.ClassDef():
                    if self._collect_class_members(member):
                        return True
                case ast.Assign() | ast.AnnAssign() | ast.Expr():
                    if self._handle_fixture_registration_stmt(member):
                        return True
                    self._class_body_stmts.append(member)
                    body_stmts.append(member)
                case _:
                    pass
        if class_fixtures or class_tests:
            self._test_classes.append(
                _TestClassScope(tuple(methods), tuple(class_fixtures), tuple(class_tests), tuple(body_stmts))
            )
        return False

    def _record_class_method(
        self,
        cls_name: str,
        member: ast.FunctionDef | ast.AsyncFunctionDef,
        methods: list[ast.FunctionDef | ast.AsyncFunctionDef],
        class_fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef],
        class_tests: list[ast.FunctionDef | ast.AsyncFunctionDef],
    ) -> bool:
        methods.append(member)
        if any(self._is_fixture_decorator(dec) for dec in member.decorator_list):
            if any(not self._is_fixture_decorator(dec) for dec in member.decorator_list):
                return True
            self.fixtures.append(member)
            class_fixtures.append(member)
        elif cls_name.startswith("Test") and member.name.startswith("test"):
            self._test_funcs.append(member)
            class_tests.append(member)
        elif cls_name.startswith("Test") and member.name in _XUNIT_CLASS_HOOKS:
            self._xunit_hooks.append(_XunitHook(member, exclude_self=member.name in _XUNIT_METHOD_HOOKS))
        return False

    def _xunit_hook_is_unsafe(self, fn: ast.FunctionDef | ast.AsyncFunctionDef, *, exclude_self: bool) -> bool:
        tainted = _function_param_names(fn, exclude_self=exclude_self)
        return bool(tainted) and self._function_body_is_unsafe(
            fn,
            tainted,
            frozenset({_CallKey(fn.name, tainted)}),
            fixture_mode=True,
        )

    def _test_class_is_unsafe(self, scope: _TestClassScope, request_fixtures: frozenset[str]) -> bool:
        tainted_self_attrs: set[str] = set()
        for fn in scope.fixtures:
            tainted_self_attrs.update(
                _tainted_self_attrs_in_method(fn, _function_param_names(fn, exclude_self=True) & request_fixtures)
            )
        for fn in scope.methods:
            if fn.name in _XUNIT_METHOD_HOOKS:
                tainted_self_attrs.update(_tainted_self_attrs_in_method(fn))
        test_method_names = frozenset(fn.name for fn in scope.tests)
        if self._class_body_stmts_are_unsafe(scope.body_stmts, test_method_names):
            return True
        for fn in scope.methods:
            tainted_self_attrs.update(_referenced_self_test_methods(fn, test_method_names, self._parents))
        has_symbol_refs = bool(
            not self._is_conftest
            and self._test_symbol_names
            and any(_loaded_names_in(fn) & self._test_symbol_names for fn in scope.methods)
        )
        if not tainted_self_attrs and not has_symbol_refs:
            return False
        own_methods = frozenset(m.name for m in scope.methods)
        frozen_attrs = frozenset(tainted_self_attrs)
        for fn in scope.methods:
            if (self_name := _first_param_name(fn)) is None:
                continue
            tainted_params = _function_param_names(fn, exclude_self=True) & request_fixtures
            if not self._is_conftest and self._test_symbol_names:
                tainted_params |= _loaded_names_in(fn) & self._test_symbol_names
            class_ctx = _ClassTaintContext(self_name, own_methods, frozen_attrs)
            if self._function_body_is_unsafe(
                fn,
                tainted_params,
                frozenset({_CallKey(fn.name, tainted_params)}),
                fixture_mode=True,
                class_ctx=class_ctx,
            ):
                return True
        return False

    def _class_body_stmts_are_unsafe(self, body_stmts: Sequence[ast.stmt], test_method_names: frozenset[str]) -> bool:
        if not body_stmts or not (body_tainted := test_method_names | self._test_symbol_names):
            return False
        bindings = self._local_bindings_for(None)
        return any(
            (_loaded_names_in(stmt) & body_tainted)
            and self._nodes_are_unsafe(
                (stmt,),
                _BodyContext(body_tainted, bindings, frozenset(), fixture_mode=True),
            )
            for stmt in body_stmts
        )

    def _request_consumer_is_unsafe(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, request_fixtures: frozenset[str]
    ) -> bool:
        tainted = _function_param_names(fn, exclude_self=False) & request_fixtures
        if not self._is_conftest and self._test_symbol_names:
            tainted |= _loaded_names_in(fn) & self._test_symbol_names
        return bool(tainted) and self._function_body_is_unsafe(
            fn,
            tainted,
            frozenset({_CallKey(fn.name, tainted)}),
            fixture_mode=True,
        )

    def _is_fixture_decorator(self, decorator: ast.expr) -> bool:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        return self._is_fixture_target(target)

    def _hook_function_is_unsafe(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        if fn.name in _UNCONDITIONAL_HOOKS or any(not self._is_safe_hook_decorator(dec) for dec in fn.decorator_list):
            return True
        return self._function_body_is_unsafe(
            fn,
            (tainted := _function_param_names(fn, exclude_self=False)),
            frozenset({_CallKey(fn.name, tainted)}),
            allow_loop_factory_dict=fn.name == "pytest_asyncio_loop_factories",
        )

    def _node_is_unsafe(self, node: ast.AST) -> bool:
        if self._is_conftest and _conftest_node_is_unsafe(node):
            return True
        match node:
            case ast.alias(name=name, asname=asname):
                return _is_pytest_hook_name(asname or name.split(".", 1)[0])
            case ast.Name(id=name, ctx=ast.Store()):
                return _is_pytest_hook_name(name)
            case ast.Name(id=name):
                return name in _ASYNC_OPTION_NAMES or name == "pluginmanager"
            case ast.Attribute():
                return self._attribute_is_unsafe(node)
            case ast.Call(func=func, keywords=keywords) if self._qualified_name(func) == "pytest.param":
                return any(
                    kw.arg is None or (kw.arg == "marks" and not self._conftest_marks_expr_is_safe(kw.value))
                    for kw in keywords
                )
            case ast.Constant(value=str(text)):
                return text in _MARK_STRINGS | _ASYNC_OPTION_NAMES or _is_pytest_hook_name(text)
            case _:
                return False

    def _conftest_marks_expr_is_safe(self, node: ast.expr) -> bool:
        match node:
            case ast.List(elts=items) | ast.Tuple(elts=items):
                return all(self._conftest_marks_expr_is_safe(item) for item in items)
            case ast.Name(id=name):
                return name in self._module_safe_mark_vars
            case _:
                return _is_safe_pytest_mark_expr(node)

    def _attribute_is_unsafe(self, node: ast.Attribute) -> bool:
        attribute = node.attr
        if attribute in _ASYNC_OPTION_NAMES or attribute in {"own_markers", "pytestmark", "_inicache"}:
            return True
        if attribute == "keywords":
            return not _is_safe_keywords_membership(node, self._parents)
        if attribute == "pluginmanager":
            return not self._is_safe_pluginmanager_attr(node)
        if attribute in _MARK_READERS:
            return _mark_reader_attr_may_read_asyncio(node, self._parents)
        if attribute == "add_marker":
            return self._add_marker_attr_may_affect_async(node)
        return False

    def _enclosing_function(self, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        current = self._parents.get(node)
        while current is not None:
            if isinstance(current, ast.FunctionDef | ast.AsyncFunctionDef):
                return current
            current = self._parents.get(current)
        return None

    def _local_bindings_for(self, fn: ast.FunctionDef | ast.AsyncFunctionDef | None) -> _FunctionLocalBindings:
        if fn is None:
            return _FunctionLocalBindings(self._module_safe_mark_vars, frozenset(), self._module_safe_container_vars)
        if (cached := self._func_bindings_cache.get(fn)) is not None:
            return cached
        bindings = _compute_function_local_bindings(
            fn,
            self._module_safe_mark_vars,
            self._module_safe_container_vars,
            self._local_container_funcs,
        )
        self._func_bindings_cache[fn] = bindings
        return bindings

    def _add_marker_attr_may_affect_async(self, node: ast.Attribute) -> bool:
        parent = self._parents.get(node)
        if not isinstance(parent, ast.Call) or parent.func is not node:
            return True
        bindings = self._local_bindings_for(self._enclosing_function(parent))
        return _add_marker_may_affect_async(parent, bindings.safe_mark_vars)

    def _is_safe_pluginmanager_attr(self, node: ast.Attribute) -> bool:
        parent = self._parents.get(node)
        if not isinstance(parent, ast.Attribute) or parent.value is not node:
            return False
        call = self._parents.get(parent)
        if not isinstance(call, ast.Call) or call.func is not parent or _has_starred_or_kwargs(call):
            return False
        match parent.attr:
            case "get_plugin" | "has_plugin":
                return _is_safe_plugin_lookup_call(call)
            case "unregister":
                bindings = self._local_bindings_for(self._enclosing_function(call))
                return _is_safe_plugin_unregister_call(call, bindings.safe_plugin_vars)
            case "register":
                return self._is_safe_plugin_register_call(call)
            case _:
                return False

    def _is_safe_plugin_register_call(self, call: ast.Call) -> bool:
        if not call.args or len(call.args) > _PAIR_ARGS_COUNT:
            return False
        plugin_expr = call.args[0]
        if not isinstance(plugin_expr, ast.Call) or not isinstance(plugin_expr.func, ast.Name):
            return False
        cls = self._local_classes.get(plugin_expr.func.id)
        if cls is None or not self._plugin_init_args_are_safe(plugin_expr):
            return False
        name_arg = call.args[1] if len(call.args) == _PAIR_ARGS_COUNT else _keyword_arg_value(call, "name")
        if (name_arg is not None and not _is_safe_non_asyncio_str(name_arg)) or any(
            kw.arg != "name" for kw in call.keywords
        ):
            return False
        return not self._local_class_is_unsafe(cls, frozenset())

    def _plugin_init_args_are_safe(self, init_call: ast.Call) -> bool:
        if _has_starred_or_kwargs(init_call):
            return False
        for arg in [*init_call.args, *(kw.value for kw in init_call.keywords)]:
            binding = self._root_import_binding(arg)
            if (
                binding is not None
                and not self._is_safe_stdlib_binding(binding)
                and not self._resolved_binding_is_safe(binding, called_symbol=_called_symbol_for_binding(arg, binding))
            ):
                return False
        return True

    def _local_class_is_unsafe(self, cls: ast.ClassDef, visited_funcs: _VisitedFuncs) -> bool:
        if cls.name in self._checked_classes:
            return False
        self._checked_classes.add(cls.name)
        methods = [
            stmt
            for stmt in _iter_runtime_statements(cls.body)
            if isinstance(stmt, ast.FunctionDef | ast.AsyncFunctionDef)
        ]
        own_methods = frozenset(stmt.name for stmt in methods)
        tainted_self_attrs = _class_tainted_self_attrs(methods)
        for stmt in methods:
            if stmt.name in _UNCONDITIONAL_HOOKS:
                return True
            is_hook = _is_pytest_hook_name(stmt.name) or self._has_hookimpl_decorator(stmt)
            if (is_hook and any(not self._is_safe_hook_decorator(dec) for dec in stmt.decorator_list)) or (
                not is_hook and stmt.decorator_list
            ):
                return True
            tainted = _function_param_names(stmt, exclude_self=True)
            self_name = _first_param_name(stmt)
            class_ctx = (
                _ClassTaintContext(self_name, own_methods, tainted_self_attrs) if self_name is not None else None
            )
            if self._function_body_is_unsafe(
                stmt,
                tainted,
                visited_funcs | {_CallKey(f"{cls.name}.{stmt.name}", tainted)},
                class_ctx=class_ctx,
            ):
                return True
        return False

    def _has_hookimpl_decorator(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        for dec in fn.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            if (isinstance(target, ast.Attribute) and target.attr == "hookimpl") or (
                isinstance(target, ast.Name) and target.id == "hookimpl"
            ):
                return True
        return False

    def _is_safe_hook_decorator(self, decorator: ast.expr) -> bool:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if not self._is_hookimpl_target(target):
            return False
        if not isinstance(decorator, ast.Call):
            return True
        if _has_starred_or_kwargs(decorator):
            return False
        for arg in [*decorator.args, *(kw.value for kw in decorator.keywords)]:
            if not isinstance(arg, ast.Constant) or (
                isinstance(arg.value, str) and (arg.value in _UNCONDITIONAL_HOOKS or "asyncio" in arg.value)
            ):
                return False
        return True

    def _is_hookimpl_target(self, target: ast.expr) -> bool:
        match target:
            case ast.Attribute(value=ast.Name() as owner, attr="hookimpl"):
                return self._qualified_name(owner) in {"pytest", "pluggy"}
            case ast.Name():
                return self._qualified_name(target) in {"pytest.hookimpl", "pluggy.hookimpl"}
            case _:
                return False

    def _is_safe_local_func_decorator(self, decorator: ast.expr) -> bool:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        return self._qualified_name(target) in _SAFE_LOCAL_FUNC_DECORATORS

    def _qualified_name(self, expr: ast.expr) -> str | None:
        match expr:
            case ast.Name(id=name):
                binding = self._imports.get(name)
                return binding.qualified if binding is not None else name
            case ast.Attribute(value=value, attr=attr):
                prefix = self._qualified_name(value)
                return f"{prefix}.{attr}" if prefix is not None else None
            case _:
                return None

    def _root_import_binding(self, expr: ast.expr) -> _ImportBinding | None:
        parts = _dotted_expr_parts(expr)
        if not parts:
            return None
        for end in range(len(parts), 0, -1):
            candidate = ".".join(parts[:end])
            if (dotted := self._dotted_imports.get(candidate)) is not None:
                return dotted
        return self._imports.get(parts[0])

    def _is_safe_stdlib_binding(self, binding: _ImportBinding) -> bool:
        if binding.level != 0:
            return False
        return (binding.module or "").split(".", 1)[0] in _SAFE_STDLIB_MODULES

    def _function_body_is_unsafe(
        self,
        fn: ast.FunctionDef | ast.AsyncFunctionDef,
        initial_tainted: frozenset[str],
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool = False,
        class_ctx: _ClassTaintContext | None = None,
        allow_loop_factory_dict: bool = False,
    ) -> bool:
        body_ctx = _BodyContext(
            tainted=_propagate_local_taint(fn, initial_tainted, class_ctx=class_ctx),
            bindings=self._local_bindings_for(fn),
            visited_funcs=visited_funcs,
            fixture_mode=fixture_mode,
            class_ctx=class_ctx,
            allow_loop_factory_dict=allow_loop_factory_dict,
            module_escape_vars=self._module_escape_vars_for(fn),
        )
        return self._nodes_are_unsafe(fn.body, body_ctx)

    def _module_escape_vars_for(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
        if not self._module_vars:
            return frozenset()
        globals_in_fn = {name for node in walk_ast(fn) if isinstance(node, ast.Global) for name in node.names}
        local_bound = _function_param_names(fn, exclude_self=False) | _function_direct_assigned_names(fn)
        return frozenset(name for name in self._module_vars if name in globals_in_fn or name not in local_bound)

    def _nodes_are_unsafe(self, nodes: Iterable[ast.AST], body_ctx: _BodyContext) -> bool:
        for root in nodes:
            for child in walk_ast(root):
                if self._body_child_is_unsafe(child, body_ctx):
                    return True
        return False

    def _body_child_is_unsafe(self, child: ast.AST, body_ctx: _BodyContext) -> bool:
        if body_ctx.module_escape_vars and _escapes_taint_to_module_var(
            child, body_ctx.tainted, body_ctx.module_escape_vars, class_ctx=body_ctx.class_ctx
        ):
            return True
        match child:
            case ast.Name(id=name) | ast.Attribute(attr=name) if "asyncio" in name or name == "_inicache":
                return not (body_ctx.allow_loop_factory_dict and self._is_safe_loop_factory_asyncio_ref(child))
            case ast.Constant(value=str(text)) if "asyncio" in text:
                return not (body_ctx.allow_loop_factory_dict and _is_safe_loop_factory_dict_key(child, self._parents))
            case ast.Attribute(attr="option") | ast.Name(id="option"):
                return _option_node_is_mutated_or_escaped(child, self._parents)
            case ast.Name(id="mark") | ast.Attribute(attr="mark") if not body_ctx.fixture_mode:
                return not _mark_node_is_safe_in_hook(child, self._parents, body_ctx.bindings.safe_mark_vars)
            case ast.Call():
                return not self._hook_call_is_safe(
                    child,
                    body_ctx.tainted,
                    body_ctx.bindings,
                    body_ctx.visited_funcs,
                    fixture_mode=body_ctx.fixture_mode,
                    class_ctx=body_ctx.class_ctx,
                )
            case _:
                return False

    def _is_safe_loop_factory_asyncio_ref(self, node: ast.AST) -> bool:
        if not isinstance(node, ast.Name) or node.id != "asyncio" or self._qualified_name(node) != "asyncio":
            return False
        parent = self._parents.get(node)
        return isinstance(parent, ast.Attribute) and parent.value is node and "asyncio" not in parent.attr

    def _hook_call_is_safe(
        self,
        call: ast.Call,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool = False,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        if self._call_has_unsafe_callback(call, tainted, bindings, visited_funcs, class_ctx=class_ctx):
            return False
        match call.func:
            case ast.Name(id=name):
                return self._name_call_is_safe(
                    call,
                    name,
                    tainted,
                    visited_funcs,
                    fixture_mode=fixture_mode,
                    class_ctx=class_ctx,
                )
            case ast.Attribute() as func:
                return self._attr_call_is_safe(
                    call,
                    func,
                    tainted,
                    bindings,
                    visited_funcs,
                    fixture_mode=fixture_mode,
                    class_ctx=class_ctx,
                )
            case _:
                return not _call_is_tainted(call, tainted, class_ctx=class_ctx)

    def _call_has_unsafe_callback(
        self,
        call: ast.Call,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        match call.func:
            case ast.Attribute(value=receiver, attr="sort"):
                return self._sort_call_has_unsafe_callback(
                    call, receiver, tainted, bindings, visited_funcs, class_ctx=class_ctx
                )
            case ast.Name(id="sorted" | "max" | "min") if call.args:
                if _any_expr_tainted(call.args, tainted, class_ctx=class_ctx) or _has_tainted_varargs(
                    call, tainted, class_ctx=class_ctx
                ):
                    if _has_starred_or_kwargs(call):
                        return True
                    if (key_expr := _keyword_arg_value(call, "key")) is not None:
                        return not self._callback_expr_is_safe(
                            key_expr, tainted, bindings, visited_funcs, class_ctx=class_ctx
                        )
            case ast.Name(id="map" | "filter"):
                if _has_starred_or_kwargs(call):
                    return _any_expr_tainted(call.args, tainted, class_ctx=class_ctx) or _has_tainted_varargs(
                        call, tainted, class_ctx=class_ctx
                    )
                if len(call.args) >= _PAIR_ARGS_COUNT and _any_expr_tainted(
                    call.args[1:], tainted, class_ctx=class_ctx
                ):
                    return not self._callback_expr_is_safe(
                        call.args[0], tainted, bindings, visited_funcs, class_ctx=class_ctx
                    )
            case _:
                pass
        return False

    def _sort_call_has_unsafe_callback(
        self,
        call: ast.Call,
        receiver: ast.expr,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        if _has_starred_or_kwargs(call):
            return True
        key_expr = _keyword_arg_value(call, "key")
        if key_expr is not None and _expr_is_tainted(receiver, tainted, class_ctx=class_ctx):
            return not self._callback_expr_is_safe(key_expr, tainted, bindings, visited_funcs, class_ctx=class_ctx)
        return False

    def _callback_expr_is_safe(
        self,
        expr: ast.expr,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        match expr:
            case ast.Lambda(args=args, body=body):
                return not self._nodes_are_unsafe(
                    (body,),
                    _BodyContext(
                        tainted=tainted | _arguments_param_names(args, exclude_self=False),
                        bindings=bindings,
                        visited_funcs=visited_funcs,
                        class_ctx=class_ctx,
                    ),
                )
            case ast.Name(id=name):
                if name in _SAFE_KEY_BUILTINS and name not in self._imports:
                    return True
                if (target_fn := self._local_funcs.get(name)) is not None:
                    params = _function_param_names(target_fn, exclude_self=False)
                    key = _CallKey(name, params)
                    if key in visited_funcs:
                        return True
                    if len(visited_funcs) >= _MAX_CALL_DEPTH:
                        return False
                    return not self._function_body_is_unsafe(target_fn, params, visited_funcs | {key})
                return False
            case ast.Attribute(value=owner, attr=attr):
                return self._is_safe_callback_attr(owner, attr)
            case ast.Call(func=func, args=args, keywords=[]):
                return (
                    self._qualified_name(func) == "operator.attrgetter"
                    and bool(args)
                    and all(
                        isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value in _PURE_DATA_ATTRS
                        for arg in args
                    )
                )
            case _:
                return False

    def _is_safe_callback_attr(self, owner: ast.expr, attr: str) -> bool:
        if attr not in _SAFE_PURE_METHODS:
            return False
        if isinstance(owner, ast.Name) and owner.id in _SAFE_CALLBACK_BUILTINS and owner.id not in self._imports:
            return True
        return self._qualified_name(owner) == "pathlib.Path"

    def _name_call_is_safe(
        self,
        call: ast.Call,
        name: str,
        tainted: frozenset[str],
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        if name not in self._imports:
            if name in _SAFE_HOOK_BUILTINS:
                return True
            if name in {"getattr", "hasattr"}:
                return _is_safe_getattr_or_hasattr(call)
        if self._qualified_name(call.func) == "xdist.get_xdist_worker_id":
            return True
        if (target_fn := self._local_funcs.get(name)) is not None:
            target_tainted = _tainted_params_for_call(target_fn, call, tainted, class_ctx=class_ctx)
            key = _CallKey(name, target_tainted)
            if key in visited_funcs:
                return True
            if len(visited_funcs) >= _MAX_CALL_DEPTH:
                return False
            return not self._function_body_is_unsafe(
                target_fn,
                target_tainted,
                visited_funcs | {key},
                fixture_mode=fixture_mode,
            )
        if (target_cls := self._local_classes.get(name)) is not None:
            return self._plugin_init_args_are_safe(call) and not self._local_class_is_unsafe(target_cls, visited_funcs)
        return self._external_call_is_safe(
            call,
            tainted,
            visited_funcs,
            fixture_mode=fixture_mode,
            class_ctx=class_ctx,
        )

    def _attr_call_is_safe(
        self,
        call: ast.Call,
        func: ast.Attribute,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        attr = func.attr
        if not fixture_mode and _is_unknown_self_method(func, class_ctx):
            return False
        if attr == "add_marker":
            return not _add_marker_may_affect_async(call, bindings.safe_mark_vars)
        if attr in _MARK_READERS:
            return not _mark_reader_attr_may_read_asyncio(func, self._parents)
        if isinstance(func.value, ast.Attribute) and func.value.attr == "pluginmanager":
            return self._is_safe_pluginmanager_attr(func.value)
        receiver_binding = self._root_import_binding(func.value)
        receiver_is_external = receiver_binding is not None and not self._is_safe_stdlib_binding(receiver_binding)
        if attr == "addoption":
            return _is_safe_addoption_call(call)
        if attr in {"getoption", "getini"}:
            return bool(call.args) and _is_safe_non_asyncio_str(call.args[0])
        if attr == "addinivalue_line":
            return _is_safe_addinivalue_line(call)
        has_tainted_args = _any_expr_tainted(call.args, tainted, class_ctx=class_ctx) or _any_expr_tainted(
            (kw.value for kw in call.keywords), tainted, class_ctx=class_ctx
        )
        if self._is_always_safe_attr_call(
            call,
            func,
            bindings,
            receiver_is_external=receiver_is_external,
            has_tainted_args=has_tainted_args,
        ):
            return True
        return self._external_call_is_safe(
            call,
            tainted,
            visited_funcs,
            fixture_mode=fixture_mode,
            class_ctx=class_ctx,
        )

    def _is_always_safe_attr_call(
        self,
        call: ast.Call,
        func: ast.Attribute,
        bindings: _FunctionLocalBindings,
        *,
        receiver_is_external: bool,
        has_tainted_args: bool,
    ) -> bool:
        attr = func.attr
        if (
            not has_tainted_args
            and not call.args
            and (attr in {"get_verbosity", "getbasetemp"} or (attr == "sort" and not receiver_is_external))
        ):
            return True
        if attr in _SAFE_PURE_METHODS and not receiver_is_external:
            return not has_tainted_args or self._is_provably_plain_container_receiver(func.value, bindings)
        return (
            (attr == "pytest_deselected" and isinstance(func.value, ast.Attribute) and func.value.attr == "hook")
            or self._qualified_name(func) == "pytest.UsageError"
            or _is_safe_pytest_mark_expr(call)
        )

    def _is_provably_plain_container_receiver(self, receiver: ast.expr, bindings: _FunctionLocalBindings) -> bool:
        current = receiver
        while isinstance(current, ast.Subscript):
            current = current.value
        if isinstance(current, ast.Name):
            return current.id in bindings.safe_container_vars
        return _is_safe_container_expr(current, self._local_container_funcs)

    def _external_call_is_safe(
        self,
        call: ast.Call,
        tainted: frozenset[str],
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        binding = self._root_import_binding(call.func)
        tainted_call = _call_is_tainted(call, tainted, class_ctx=class_ctx)
        if binding is not None and binding.level == 0:
            stdlib_safety = self._zero_level_stdlib_safety(
                call, binding, tainted, tainted_call=tainted_call, visited_funcs=visited_funcs, class_ctx=class_ctx
            )
            if stdlib_safety is not None:
                return stdlib_safety
        if tainted_call:
            return binding is not None and self._resolved_binding_is_safe(
                binding, called_symbol=_called_symbol_for_binding(call.func, binding)
            )
        if fixture_mode or binding is None:
            return True
        return self._first_party_binding_is_safe(binding)

    def _zero_level_stdlib_safety(
        self,
        call: ast.Call,
        binding: _ImportBinding,
        tainted: frozenset[str],
        *,
        tainted_call: bool,
        visited_funcs: _VisitedFuncs,
        class_ctx: _ClassTaintContext | None,
    ) -> bool | None:
        root_mod = (binding.module or "").split(".", 1)[0]
        if root_mod in _SAFE_STDLIB_MODULES:
            if not tainted_call:
                return True
            return self._tainted_stdlib_call_is_safe(call, tainted, visited_funcs, class_ctx=class_ctx)
        if root_mod == "os" and _is_safe_os_read(call.func):
            return True
        return None

    def _first_party_binding_is_safe(self, binding: _ImportBinding) -> bool:
        if binding.level > 0:
            return self._resolved_binding_is_safe(binding)
        if (binding.module or "").split(".", 1)[0] in _UNSAFE_EXTERNAL_MODULES:
            return False
        resolved = (
            self._resolve_import(f"{binding.module}.{binding.name}", 0) if binding.module and binding.name else None
        )
        if resolved is None:
            resolved = self._resolve_import(binding.module, 0)
        return True if resolved is None else self._check_resolved(resolved)

    def _tainted_stdlib_call_is_safe(
        self,
        call: ast.Call,
        tainted: frozenset[str],
        visited_funcs: _VisitedFuncs,
        *,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        empty_bindings = _FunctionLocalBindings(frozenset(), frozenset())
        if (key_expr := _keyword_arg_value(call, "key")) is not None and not self._callback_expr_is_safe(
            key_expr, tainted, empty_bindings, visited_funcs, class_ctx=class_ctx
        ):
            return False
        return all(
            self._stdlib_arg_is_safe(arg, tainted, empty_bindings, visited_funcs, class_ctx=class_ctx)
            for arg in [*call.args, *(kw.value for kw in call.keywords if kw.arg != "key")]
        )

    def _stdlib_arg_is_safe(
        self,
        arg: ast.expr,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        class_ctx: _ClassTaintContext | None,
    ) -> bool:
        if isinstance(arg, ast.Lambda) or (isinstance(arg, ast.Name) and arg.id in self._local_funcs):
            return self._callback_expr_is_safe(arg, tainted, bindings, visited_funcs, class_ctx=class_ctx)
        arg_binding = self._root_import_binding(arg)
        return (
            arg_binding is None
            or self._is_safe_stdlib_binding(arg_binding)
            or self._resolved_binding_is_safe(arg_binding, called_symbol=_called_symbol_for_binding(arg, arg_binding))
        )


def _is_type_checking_guard(statement: ast.stmt) -> bool:
    return isinstance(statement, ast.If) and (
        (isinstance(statement.test, ast.Name) and statement.test.id == "TYPE_CHECKING")
        or (isinstance(statement.test, ast.Attribute) and statement.test.attr == "TYPE_CHECKING")
    )


def _iter_runtime_statements(statements: Sequence[ast.stmt]) -> list[ast.stmt]:
    found: list[ast.stmt] = []
    for stmt in statements:
        if _is_type_checking_guard(stmt):
            continue
        found.append(stmt)
        match stmt:
            case ast.If(body=body, orelse=orelse):
                found.extend(_iter_runtime_statements(body))
                found.extend(_iter_runtime_statements(orelse))
            case (
                ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
                | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody)
            ):
                found.extend(_iter_runtime_statements(body))
                for handler in handlers:
                    found.extend(_iter_runtime_statements(handler.body))
                found.extend(_iter_runtime_statements(orelse))
                found.extend(_iter_runtime_statements(finalbody))
            case ast.With(body=body) | ast.AsyncWith(body=body):
                found.extend(_iter_runtime_statements(body))
            case ast.Match(cases=cases):
                for match_case in cases:
                    found.extend(_iter_runtime_statements(match_case.body))
            case (
                ast.For(body=body, orelse=orelse)
                | ast.AsyncFor(body=body, orelse=orelse)
                | ast.While(body=body, orelse=orelse)
            ):
                found.extend(_iter_runtime_statements(body))
                found.extend(_iter_runtime_statements(orelse))
            case _:
                pass
    return found


def _dotted_expr_parts(expr: ast.expr) -> list[str]:
    parts: list[str] = []
    current: ast.expr = expr
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return []
    parts.append(current.id)
    parts.reverse()
    return parts


def _first_param_name(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str | None:
    pos = (*fn.args.posonlyargs, *fn.args.args)
    return pos[0].arg if pos else None


_DYNAMIC_NAME: Final = object()


def _called_symbol_for_binding(expr: ast.expr, binding: _ImportBinding) -> str | None:
    match expr:
        case ast.Attribute(attr=attr):
            return attr
        case ast.Name() if binding.from_import:
            return binding.name
        case _:
            return None


def _request_carrying_fixtures(
    fixtures: Sequence[_FixtureEntry],
    aliases: Sequence[_FixtureAliasLink],
) -> frozenset[str] | None:
    carrying: set[str] = {"request", "pytestconfig"}
    changed = True
    while changed:
        if (step := _advance_request_carrying_fixtures(fixtures, aliases, carrying)) is None:
            return None
        changed = step
    return frozenset(carrying)


def _advance_request_carrying_fixtures(
    fixtures: Sequence[_FixtureEntry],
    aliases: Sequence[_FixtureAliasLink],
    carrying: set[str],
) -> bool | None:
    changed = False
    for entry in fixtures:
        if (not entry.has_dynamic_name and entry.exposed_names <= carrying) or not (
            tainted_params := _function_param_names(entry.fn, exclude_self=False) & carrying
        ):
            continue
        if _fixture_exposes_tainted_value(entry.fn, frozenset(tainted_params)):
            if entry.has_dynamic_name:
                return None
            carrying.update(entry.exposed_names)
            changed = True
    return _propagate_fixture_alias_links(aliases, carrying) or changed


def _propagate_fixture_alias_links(aliases: Sequence[_FixtureAliasLink], carrying: set[str]) -> bool:
    changed = False
    for link in aliases:
        if (
            link.original in carrying
            and link.original not in {"request", "pytestconfig"}
            and link.alias not in carrying
        ):
            carrying.add(link.alias)
            changed = True
    return changed


def _fixture_exposes_tainted_value(fn: ast.FunctionDef | ast.AsyncFunctionDef, tainted_params: frozenset[str]) -> bool:
    tainted = _propagate_local_taint(fn, tainted_params)
    return any(
        isinstance(node, ast.Return | ast.Yield | ast.YieldFrom)
        and node.value is not None
        and _expr_is_tainted(node.value, tainted)
        for node in walk_ast(fn)
    )


def _is_safe_container_expr(expr: ast.expr, local_container_funcs: frozenset[str]) -> bool:
    match expr:
        case (
            ast.List()
            | ast.Tuple()
            | ast.Set()
            | ast.Dict()
            | ast.Constant()
            | ast.JoinedStr()
            | ast.ListComp()
            | ast.SetComp()
            | ast.DictComp()
        ):
            return True
        case ast.Call(func=ast.Name(id=name)):
            return name in _SAFE_CONTAINER_BUILTINS or name in local_container_funcs
        case ast.Call(func=ast.Attribute(value=ast.Name(id=mod), attr=attr)) if (
            mod,
            attr,
        ) in _SAFE_CONTAINER_QUALIFIED:
            return True
        case ast.Call(func=ast.Attribute(value=inner, attr=attr)) if attr in _SAFE_PURE_METHODS:
            return _is_safe_container_expr(inner, local_container_funcs)
        case _:
            return False


def _function_returns_safe_container(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    returns = [node for node in walk_ast(fn) if isinstance(node, ast.Return)]
    return bool(returns) and all(
        ret.value is not None and _is_safe_container_expr(ret.value, frozenset()) for ret in returns
    )


def _extract_call_stmt(stmt: ast.stmt) -> _ExtractedCallStmt | None:
    match stmt:
        case ast.Assign(targets=targets, value=ast.Call() as value):
            return _ExtractedCallStmt(value, tuple(target.id for target in targets if isinstance(target, ast.Name)))
        case ast.AnnAssign(target=target, value=ast.Call() as value):
            return _ExtractedCallStmt(value, (target.id,) if isinstance(target, ast.Name) else ())
        case ast.Expr(value=ast.Call() as value):
            return _ExtractedCallStmt(value, ())
        case _:
            return None


def _resolved_module_defines_fixture(
    resolved: _ResolvedPlugin,
    name: str,
    *,
    resolve_from: Callable[[Path, str | None, int], _ResolvedPlugin | None],
    seen: set[_ReexportKey],
    depth: int,
) -> bool:
    key = _ReexportKey(resolved.path, name)
    if depth > _MAX_REEXPORT_DEPTH or resolved.tree is None or key in seen:
        return False
    seen.add(key)
    if _module_defines_fixture(resolved.tree, name):
        return True
    return _reexport_defines_fixture(resolved, name, resolve_from=resolve_from, seen=seen, depth=depth)


def _reexport_defines_fixture(
    resolved: _ResolvedPlugin,
    name: str,
    *,
    resolve_from: Callable[[Path, str | None, int], _ResolvedPlugin | None],
    seen: set[_ReexportKey],
    depth: int,
) -> bool:
    if resolved.tree is None:
        return False
    stmts = _iter_runtime_statements(resolved.tree.body)
    target_names = _expand_local_name_aliases(stmts, name)
    return any(
        _import_from_reexports_fixture(
            stmt, resolved.path, target_name, resolve_from=resolve_from, seen=seen, depth=depth
        )
        for target_name in target_names
        for stmt in stmts
        if isinstance(stmt, ast.ImportFrom) and stmt.module != "__future__"
    ) or any(
        _attr_assign_reexports_fixture(
            resolved.path, stmts, target_name, resolve_from=resolve_from, seen=seen, depth=depth
        )
        for target_name in target_names
    )


def _expand_local_name_aliases(stmts: Sequence[ast.stmt], name: str) -> frozenset[str]:
    names = {name}
    changed = True
    while changed:
        changed = False
        for stmt in stmts:
            match stmt:
                case (
                    ast.Assign(targets=[ast.Name(id=bound)], value=ast.Name(id=source))
                    | ast.AnnAssign(target=ast.Name(id=bound), value=ast.Name(id=source))
                ) if bound in names and source not in names:
                    names.add(source)
                    changed = True
                case _:
                    pass
    return frozenset(names)


def _attr_assign_reexports_fixture(
    origin_path: Path,
    stmts: Sequence[ast.stmt],
    name: str,
    *,
    resolve_from: Callable[[Path, str | None, int], _ResolvedPlugin | None],
    seen: set[_ReexportKey],
    depth: int,
) -> bool:
    module_imports = _collect_module_import_targets(stmts)
    for stmt in stmts:
        if (attr_expr := _assigned_attribute_for_name(stmt, name)) is None or (
            imp := _lookup_module_import_target(attr_expr.value, module_imports)
        ) is None:
            continue
        if (next_resolved := resolve_from(origin_path, imp.module, imp.level)) is not None and (
            _resolved_module_defines_fixture(
                next_resolved,
                attr_expr.attr,
                resolve_from=resolve_from,
                seen=seen,
                depth=depth + 1,
            )
        ):
            return True
    return False


@dataclass(frozen=True, slots=True)
class _ModuleImportTarget:
    module: str
    level: int


def _collect_module_import_targets(stmts: Sequence[ast.stmt]) -> dict[str, _ModuleImportTarget]:
    targets: dict[str, _ModuleImportTarget] = {}
    for stmt in stmts:
        _record_module_import_target(stmt, targets)
    return targets


def _record_module_import_target(stmt: ast.stmt, targets: dict[str, _ModuleImportTarget]) -> None:
    match stmt:
        case ast.Import(names=aliases):
            for alias in aliases:
                targets[alias.asname or alias.name] = _ModuleImportTarget(alias.name, 0)
        case ast.ImportFrom(module=module, level=level, names=aliases) if module != "__future__":
            for alias in aliases:
                if alias.name != "*":
                    mod_name = f"{module}.{alias.name}" if module else alias.name
                    targets[alias.asname or alias.name] = _ModuleImportTarget(mod_name, level)
        case _:
            pass


def _lookup_module_import_target(
    expr: ast.expr, module_imports: Mapping[str, _ModuleImportTarget]
) -> _ModuleImportTarget | None:
    parts = _dotted_expr_parts(expr)
    if not parts:
        return None
    for end in range(len(parts), 0, -1):
        if (found := module_imports.get(".".join(parts[:end]))) is not None:
            return found
    return None


def _assigned_attribute_value(stmt: ast.stmt) -> ast.Attribute | None:
    match stmt:
        case ast.Assign(targets=[ast.Name()], value=ast.Attribute() as attr):
            return attr
        case ast.AnnAssign(target=ast.Name(), value=ast.Attribute() as attr):
            return attr
        case _:
            return None


def _assigned_attribute_for_name(stmt: ast.stmt, name: str) -> ast.Attribute | None:
    match stmt:
        case ast.Assign(targets=targets, value=ast.Attribute() as attr) if any(
            isinstance(target, ast.Name) and target.id == name for target in targets
        ):
            return attr
        case ast.AnnAssign(target=ast.Name(id=target_name), value=ast.Attribute() as attr) if target_name == name:
            return attr
        case _:
            return None


def _import_from_reexports_fixture(
    stmt: ast.ImportFrom,
    origin_path: Path,
    name: str,
    *,
    resolve_from: Callable[[Path, str | None, int], _ResolvedPlugin | None],
    seen: set[_ReexportKey],
    depth: int,
) -> bool:
    for alias in stmt.names:
        if (target := _matching_reexport_target(alias, name, stmt.module)) is None:
            continue
        if (next_resolved := resolve_from(origin_path, target.module, stmt.level)) is not None and (
            _resolved_module_defines_fixture(
                next_resolved,
                target.name,
                resolve_from=resolve_from,
                seen=seen,
                depth=depth + 1,
            )
        ):
            return True
    return False


@dataclass(frozen=True, slots=True)
class _ReexportTarget:
    module: str
    name: str


def _matching_reexport_target(alias: ast.alias, name: str, module: str | None) -> _ReexportTarget | None:
    if alias.name == "*":
        target_name = name
    elif (alias.asname or alias.name) == name:
        target_name = alias.name
    else:
        return None
    target_mod = module or alias.name
    return None if target_mod == "*" else _ReexportTarget(target_mod, target_name)


def _module_defines_fixture(tree: ast.Module, name: str) -> bool:
    imports = ImportIndex.from_tree(tree)
    aliases = _tree_fixture_aliases(tree, imports)
    return any(
        _statement_defines_fixture_named(stmt, name, imports, aliases) for stmt in _iter_runtime_statements(tree.body)
    )


def _statement_defines_fixture_named(stmt: ast.stmt, name: str, imports: ImportIndex, aliases: frozenset[str]) -> bool:
    match stmt:
        case ast.FunctionDef() | ast.AsyncFunctionDef() if stmt.name == name or _fixture_exposed_name(stmt) == name:
            return any(
                _expr_is_fixture_target(dec.func if isinstance(dec, ast.Call) else dec, imports, aliases)
                for dec in stmt.decorator_list
            )
        case ast.Assign(targets=targets, value=ast.Call() as call) if any(
            isinstance(target, ast.Name) and target.id == name for target in targets
        ):
            return _call_registers_fixture(call, imports, aliases)
        case ast.AnnAssign(target=ast.Name(id=target_name), value=ast.Call() as call) if target_name == name:
            return _call_registers_fixture(call, imports, aliases)
        case _:
            return False


def _tree_fixture_aliases(tree: ast.Module, imports: ImportIndex) -> frozenset[str]:
    aliases: set[str] = set()
    changed = True
    while changed:
        changed = False
        for stmt in _iter_runtime_statements(tree.body):
            name = _fixture_alias_defined_by(stmt, imports, aliases)
            if name is not None and name not in aliases:
                aliases.add(name)
                changed = True
    return frozenset(aliases)


def _fixture_alias_defined_by(stmt: ast.stmt, imports: ImportIndex, aliases: set[str]) -> str | None:
    def _is_target(expr: ast.expr) -> bool:
        return _expr_is_fixture_target(expr, imports, aliases)

    match stmt:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if _function_wraps_or_defines_fixture(
            stmt, _is_target
        ):
            return name
        case (
            ast.Assign(targets=[ast.Name(id=name)], value=value)
            | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
        ) if _expr_is_fixture_alias(value, imports, aliases):
            return name
        case _:
            return None


def _expr_is_fixture_target(expr: ast.expr, imports: ImportIndex, aliases: set[str] | frozenset[str]) -> bool:
    return is_fixture_name(expr, imports=imports) or (isinstance(expr, ast.Name) and expr.id in aliases)


def _expr_is_fixture_alias(expr: ast.expr, imports: ImportIndex, aliases: set[str] | frozenset[str]) -> bool:
    if _expr_is_fixture_target(expr, imports, aliases):
        return True
    if not isinstance(expr, ast.Call):
        return False
    if _expr_is_fixture_target(expr.func, imports, aliases) and (
        not expr.args or isinstance(expr.args[0], ast.Constant)
    ):
        return True
    return (
        imports.resolved_qualified_name(expr.func) == "functools.partial"
        and bool(expr.args)
        and _expr_is_fixture_target(expr.args[0], imports, aliases)
    )


def _call_registers_fixture(call: ast.Call, imports: ImportIndex, aliases: frozenset[str]) -> bool:
    if isinstance(call.func, ast.Call) and _expr_is_fixture_target(call.func.func, imports, aliases):
        return True
    return _expr_is_fixture_target(call.func, imports, aliases)


def _function_wraps_or_defines_fixture(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, is_fixture_target: Callable[[ast.expr], bool]
) -> bool:
    for node in walk_ast(fn):
        if node is fn:
            continue
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if any(
                is_fixture_target(dec.func if isinstance(dec, ast.Call) else dec) for dec in node.decorator_list
            ):
                return True
            case ast.Call(func=func) if is_fixture_target(func):
                return True
            case _:
                pass
    return False


def _resolve_fixture_name(fn: ast.FunctionDef | ast.AsyncFunctionDef, str_constants: Mapping[str, str]) -> str | None:
    for dec in fn.decorator_list:
        if not isinstance(dec, ast.Call):
            continue
        resolved = _resolve_decorator_call_name(dec, str_constants)
        if resolved is _DYNAMIC_NAME:
            return None
        if isinstance(resolved, str):
            return resolved
    return fn.name


def _resolve_decorator_call_name(call: ast.Call, str_constants: Mapping[str, str]) -> str | object | None:
    if any(kw.arg is None for kw in call.keywords):
        return _DYNAMIC_NAME
    for kw in call.keywords:
        if kw.arg != "name":
            continue
        match kw.value:
            case ast.Constant(value=str(text)):
                return text
            case ast.Name(id=name):
                return str_constants.get(name, _DYNAMIC_NAME)
            case _:
                return _DYNAMIC_NAME
    return None


def _fixture_exposed_name(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    return _resolve_fixture_name(fn, {}) or fn.name


def _has_starred_or_kwargs(call: ast.Call) -> bool:
    return any(isinstance(arg, ast.Starred) for arg in call.args) or any(kw.arg is None for kw in call.keywords)


def _keyword_arg_value(call: ast.Call, name: str) -> ast.expr | None:
    return next((kw.value for kw in call.keywords if kw.arg == name), None)


def _is_unknown_self_method(func: ast.Attribute, class_ctx: _ClassTaintContext | None) -> bool:
    return (
        class_ctx is not None
        and isinstance(func.value, ast.Name)
        and func.value.id == class_ctx.self_name
        and func.attr not in class_ctx.own_methods
    )


def _is_safe_addoption_call(call: ast.Call) -> bool:
    return not any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and "asyncio" in node.value
        for node in walk_ast(call)
    )


def _class_tainted_self_attrs(methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]) -> frozenset[str]:
    tainted_attrs: set[str] = set()
    for fn in methods:
        tainted_attrs.update(_tainted_self_attrs_in_method(fn))
    return frozenset(tainted_attrs)


def _tainted_self_attrs_in_method(
    fn: ast.FunctionDef | ast.AsyncFunctionDef, initial: frozenset[str] | None = None
) -> set[str]:
    if (self_name := _first_param_name(fn)) is None:
        return set()
    seed = _function_param_names(fn, exclude_self=True) if initial is None else initial
    if not seed:
        return set()
    tainted = _propagate_local_taint(fn, seed)
    found: set[str] = set()
    for node in walk_ast(fn):
        found.update(_node_tainted_self_attrs(node, self_name, tainted))
    return found


def _node_tainted_self_attrs(node: ast.AST, self_name: str, tainted: frozenset[str]) -> list[str]:
    targets = _tainted_mutation_targets(node, tainted)
    return [attr for target in targets if (attr := _self_attr_root(target, self_name)) is not None]


def _tainted_mutation_targets(node: ast.AST, tainted: frozenset[str]) -> Sequence[ast.AST]:
    match node:
        case ast.Assign(targets=targets, value=value) if _expr_is_tainted(value, tainted):
            return targets
        case ast.AnnAssign(target=target, value=ast.expr() as value) if _expr_is_tainted(value, tainted):
            return (target,)
        case ast.AugAssign(target=target, value=value) if _expr_is_tainted(value, tainted):
            return (target,)
        case ast.Call(func=ast.Attribute(value=receiver, attr=method_name)) if method_name in _CONTAINER_MUTATORS and (
            _any_expr_tainted(node.args, tainted) or _any_expr_tainted((kw.value for kw in node.keywords), tainted)
        ):
            return (receiver,)
        case _:
            return ()


def _self_attr_root(expr: ast.AST, self_name: str) -> str | None:
    current = expr
    while isinstance(current, ast.Subscript):
        current = current.value
    if isinstance(current, ast.Attribute) and isinstance(current.value, ast.Name) and current.value.id == self_name:
        return current.attr
    return None


def _referenced_self_test_methods(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    test_method_names: frozenset[str],
    parents: Mapping[ast.AST, ast.AST],
) -> set[str]:
    if not test_method_names or (self_name := _first_param_name(fn)) is None:
        return set()
    found: set[str] = set()
    for node in walk_ast(fn):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == self_name
            and node.attr in test_method_names
        ):
            parent = parents.get(node)
            if not (isinstance(parent, ast.Call) and parent.func is node):
                found.add(node.attr)
    return found


def _escapes_taint_to_module_var(
    node: ast.AST,
    tainted: frozenset[str],
    module_escape_vars: frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    match node:
        case ast.Assign(targets=targets, value=value) if _expr_is_tainted(value, tainted, class_ctx=class_ctx):
            return any(_root_expr_name(target) in module_escape_vars for target in targets)
        case ast.AnnAssign(target=target, value=ast.expr() as value) if _expr_is_tainted(
            value, tainted, class_ctx=class_ctx
        ):
            return _root_expr_name(target) in module_escape_vars
        case ast.AugAssign(target=target, value=value) if _expr_is_tainted(value, tainted, class_ctx=class_ctx):
            return _root_expr_name(target) in module_escape_vars
        case ast.Call(func=ast.Attribute(value=receiver, attr=method_name)) if (
            method_name in _CONTAINER_MUTATORS
            and _root_expr_name(receiver) in module_escape_vars
            and (
                _any_expr_tainted(node.args, tainted, class_ctx=class_ctx)
                or _any_expr_tainted((kw.value for kw in node.keywords), tainted, class_ctx=class_ctx)
            )
        ):
            return True
        case _:
            return False


def _root_expr_name(expr: ast.AST) -> str | None:
    current = expr
    while isinstance(current, ast.Subscript | ast.Attribute):
        current = current.value
    return current.id if isinstance(current, ast.Name) else None


def _function_direct_assigned_names(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(fn):
        names.update(_direct_assigned_names_from_node(node))
    return frozenset(names)


def _direct_assigned_names_from_node(node: ast.AST) -> list[str]:
    match node:
        case ast.Assign(targets=targets):
            return [name for target in targets for name in _direct_target_names(target)]
        case (
            ast.AnnAssign(target=ast.Name(id=name))
            | ast.For(target=ast.Name(id=name))
            | ast.AsyncFor(target=ast.Name(id=name))
            | ast.withitem(optional_vars=ast.Name(id=name))
            | ast.ExceptHandler(name=str(name))
        ):
            return [name]
        case _:
            return []


def _direct_target_names(target: ast.AST) -> list[str]:
    match target:
        case ast.Name(id=name):
            return [name]
        case ast.Tuple(elts=elts) | ast.List(elts=elts):
            return [elt.id for elt in elts if isinstance(elt, ast.Name)]
        case _:
            return []


def _loaded_names_in(node: ast.AST) -> frozenset[str]:
    return frozenset(
        child.id for child in walk_ast(node) if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
    )


def _is_safe_loop_factory_dict_key(node: ast.Constant, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if node.value != "asyncio":
        return False
    parent = parents.get(node)
    return isinstance(parent, ast.Dict) and node in parent.keys


def _is_safe_addinivalue_line(call: ast.Call) -> bool:
    if (
        len(call.args) < _PAIR_ARGS_COUNT
        or any(isinstance(arg, ast.Starred) for arg in call.args)
        or any(kw.arg is None for kw in call.keywords)
    ):
        return False
    name_arg, line_arg = call.args[0], call.args[1]
    if (
        not isinstance(name_arg, ast.Constant)
        or not isinstance(name_arg.value, str)
        or "asyncio" in name_arg.value.lower()
    ):
        return False
    if name_arg.value == "markers":
        return (
            isinstance(line_arg, ast.Constant)
            and isinstance(line_arg.value, str)
            and "asyncio" not in line_arg.value.lower()
        )
    return not any(
        isinstance(child, ast.Constant) and isinstance(child.value, str) and "asyncio" in child.value.lower()
        for child in walk_ast(line_arg)
    )


def _runtime_loaded_names(statements: Sequence[ast.stmt]) -> frozenset[str]:
    names: set[str] = set()
    for stmt in statements:
        if isinstance(stmt, ast.If) and _is_type_checking_guard(stmt):
            for node in walk_ast(stmt.test):
                if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                    names.add(node.id)
            continue
        for node in walk_ast(stmt):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                names.add(node.id)
    return frozenset(names)


def _statement_assigned_names(stmt: ast.stmt) -> list[str]:
    names: list[str] = []
    match stmt:
        case ast.Assign(targets=targets):
            for target in targets:
                names.extend(_target_names(target))
        case ast.AnnAssign(target=target):
            names.extend(_target_names(target))
        case ast.AugAssign(target=target):
            names.extend(_target_names(target))
        case ast.Delete(targets=targets):
            for target in targets:
                names.extend(_target_names(target))
        case _:
            pass
    return names


def _target_names(target: ast.AST) -> list[str]:
    names: list[str] = []
    for node in walk_ast(target):
        match node:
            case ast.Name(id=name):
                names.append(name)
            case ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                names.append(name)
            case ast.MatchMapping(rest=str(name)):
                names.append(name)
            case _:
                pass
    return names


def _function_param_names(fn: ast.FunctionDef | ast.AsyncFunctionDef, *, exclude_self: bool) -> frozenset[str]:
    return _arguments_param_names(fn.args, exclude_self=exclude_self)


def _arguments_param_names(args: ast.arguments, *, exclude_self: bool) -> frozenset[str]:
    names = [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]
    if args.vararg is not None:
        names.append(args.vararg.arg)
    if args.kwarg is not None:
        names.append(args.kwarg.arg)
    if exclude_self and names:
        names = names[1:]
    return frozenset(names)


def _tainted_params_for_call(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    call: ast.Call,
    tainted: frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> frozenset[str]:
    all_params = _function_param_names(fn, exclude_self=False)
    if _has_tainted_varargs(call, tainted, class_ctx=class_ctx):
        return all_params
    pos_params = [arg.arg for arg in (*fn.args.posonlyargs, *fn.args.args)]
    result: set[str] = set()
    for idx, arg in enumerate(call.args):
        if _expr_is_tainted(arg, tainted, class_ctx=class_ctx):
            if idx < len(pos_params):
                result.add(pos_params[idx])
            elif fn.args.vararg is not None:
                result.add(fn.args.vararg.arg)
    for kw in call.keywords:
        if kw.arg is not None and _expr_is_tainted(kw.value, tainted, class_ctx=class_ctx):
            if kw.arg in all_params:
                result.add(kw.arg)
            elif fn.args.kwarg is not None:
                result.add(fn.args.kwarg.arg)
    return frozenset(result)


def _has_tainted_varargs(
    call: ast.Call,
    tainted: frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    return any(
        isinstance(arg, ast.Starred) and _expr_is_tainted(arg.value, tainted, class_ctx=class_ctx) for arg in call.args
    ) or any(kw.arg is None and _expr_is_tainted(kw.value, tainted, class_ctx=class_ctx) for kw in call.keywords)


def _propagate_local_taint(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    initial: frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None = None,
) -> frozenset[str]:
    tainted = set(initial)
    changed = True
    while changed:
        changed = False
        for node in walk_ast(fn):
            if _propagate_node_taint(node, fn, tainted, class_ctx=class_ctx):
                changed = True
    return frozenset(tainted)


def _propagate_node_taint(
    node: ast.AST,
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    tainted: set[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    if (
        (transfer := _taint_transfer(node)) is not None
        and _expr_is_tainted(transfer.source, tainted, class_ctx=class_ctx)
        and _record_tainted_targets(transfer.targets, tainted)
    ):
        return True
    if (mutated := _local_mutation_tainted_name(node, tainted, class_ctx=class_ctx)) is not None and (
        mutated not in tainted
    ):
        tainted.add(mutated)
        return True
    if (
        node is not fn
        and isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        and node.name not in tainted
        and _nested_def_captures_taint(node, tainted, class_ctx=class_ctx)
    ):
        tainted.add(node.name)
        return True
    return False


def _local_mutation_tainted_name(
    node: ast.AST,
    tainted: set[str] | frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> str | None:
    self_name = None if class_ctx is None else class_ctx.self_name
    match node:
        case ast.AugAssign(target=target, value=value) if _expr_is_tainted(value, tainted, class_ctx=class_ctx):
            name = _root_expr_name(target)
        case ast.Call(func=ast.Attribute(value=receiver, attr=method_name)) if method_name in _CONTAINER_MUTATORS and (
            _any_expr_tainted(node.args, tainted, class_ctx=class_ctx)
            or _any_expr_tainted((kw.value for kw in node.keywords), tainted, class_ctx=class_ctx)
        ):
            name = _root_expr_name(receiver)
        case _:
            return None
    return None if name is None or name == self_name else name


def _nested_def_captures_taint(
    defn: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef,
    tainted: set[str] | frozenset[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    parents = _parent_map(defn)
    for child in walk_ast(defn):
        if not isinstance(child, ast.expr):
            continue
        match parents.get(child):
            case ast.Attribute(value=value) if value is child:
                continue
            case ast.Call() as parent if _call_returns_pure_value(parent):
                continue
            case _:
                pass
        if _expr_is_tainted(child, tainted, class_ctx=class_ctx):
            return True
    return False


def _taint_transfer(node: ast.AST) -> _TaintTransfer | None:
    match node:
        case ast.Assign(targets=targets, value=value):
            return _TaintTransfer(tuple(targets), value)
        case ast.AnnAssign(target=target, value=ast.expr() as value):
            return _TaintTransfer((target,), value)
        case ast.NamedExpr(target=target, value=value):
            return _TaintTransfer((target,), value)
        case ast.For(target=target, iter=iterable) | ast.AsyncFor(target=target, iter=iterable):
            return _TaintTransfer((target,), iterable)
        case ast.comprehension(target=target, iter=iterable):
            return _TaintTransfer((target,), iterable)
        case ast.withitem(context_expr=context_expr, optional_vars=ast.expr() as target):
            return _TaintTransfer((target,), context_expr)
        case ast.Match(subject=subject, cases=cases):
            return _TaintTransfer(tuple(match_case.pattern for match_case in cases), subject)
        case _:
            return None


def _record_tainted_targets(targets: Sequence[ast.AST], tainted: set[str]) -> bool:
    changed = False
    for target in targets:
        for name in _target_names(target):
            if name not in tainted:
                tainted.add(name)
                changed = True
    return changed


def _any_expr_tainted(
    exprs: Iterable[ast.expr],
    tainted: frozenset[str] | set[str],
    *,
    class_ctx: _ClassTaintContext | None = None,
) -> bool:
    return any(_expr_is_tainted(expr, tainted, class_ctx=class_ctx) for expr in exprs)


def _attr_expr_is_tainted(
    value: ast.expr,
    attr: str,
    tainted: frozenset[str] | set[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    if (
        class_ctx is not None
        and isinstance(value, ast.Name)
        and value.id == class_ctx.self_name
        and attr in class_ctx.tainted_self_attrs
    ):
        return True
    if not _expr_is_tainted(value, tainted, class_ctx=class_ctx) or attr in _PURE_DATA_ATTRS:
        return False
    return not (isinstance(value, ast.Attribute) and value.attr == "option" and "asyncio" not in attr)


def _expr_is_tainted(
    expr: ast.expr,
    tainted: frozenset[str] | set[str],
    *,
    class_ctx: _ClassTaintContext | None = None,
) -> bool:
    match expr:
        case ast.Constant() | ast.Compare() | ast.JoinedStr():
            return False
        case ast.Name(id=name):
            return name in tainted
        case ast.Attribute(value=value, attr=attr):
            return _attr_expr_is_tainted(value, attr, tainted, class_ctx=class_ctx)
        case ast.Subscript(value=value) | ast.Starred(value=value):
            return _expr_is_tainted(value, tainted, class_ctx=class_ctx)
        case ast.List(elts=elts) | ast.Tuple(elts=elts) | ast.Set(elts=elts):
            return _any_expr_tainted(elts, tainted, class_ctx=class_ctx)
        case ast.Dict(keys=keys, values=values):
            return _any_expr_tainted((k for k in keys if k is not None), tainted, class_ctx=class_ctx) or (
                _any_expr_tainted(values, tainted, class_ctx=class_ctx)
            )
        case ast.ListComp(elt=elt) | ast.SetComp(elt=elt) | ast.GeneratorExp(elt=elt):
            return _expr_is_tainted(elt, tainted, class_ctx=class_ctx)
        case (
            ast.DictComp(key=left, value=right) | ast.IfExp(body=left, orelse=right) | ast.BinOp(left=left, right=right)
        ):
            return _expr_is_tainted(left, tainted, class_ctx=class_ctx) or _expr_is_tainted(
                right, tainted, class_ctx=class_ctx
            )
        case ast.BoolOp(values=values):
            return _any_expr_tainted(values, tainted, class_ctx=class_ctx)
        case ast.UnaryOp(operand=operand):
            return _expr_is_tainted(operand, tainted, class_ctx=class_ctx)
        case ast.Await(value=value) | ast.NamedExpr(value=value):
            return _expr_is_tainted(value, tainted, class_ctx=class_ctx)
        case ast.Lambda(body=body):
            return _expr_is_tainted(body, tainted, class_ctx=class_ctx)
        case ast.Call():
            return not _call_returns_pure_value(expr) and _call_is_tainted(expr, tainted, class_ctx=class_ctx)
        case _:
            return False


def _call_returns_pure_value(call: ast.Call) -> bool:
    match call.func:
        case ast.Name(id=name) if name in {
            "abs",
            "all",
            "any",
            "bool",
            "bytes",
            "float",
            "int",
            "isinstance",
            "issubclass",
            "len",
            "str",
            "sum",
            "Counter",
        }:
            return True
        case ast.Name(id="getattr") if (
            len(call.args) >= _PAIR_ARGS_COUNT
            and isinstance(call.args[1], ast.Constant)
            and call.args[1].value in {"failures_db", "fixturenames", "param", "sock"}
        ):
            return True
        case ast.Attribute(attr="get") if (
            call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value == "param"
        ):
            return True
        case ast.Attribute(attr=attr) if attr in {
            "as_posix",
            "decode",
            "encode",
            "exists",
            "getbasetemp",
            "getini",
            "getoption",
            "get_verbosity",
            "hexdigest",
            "is_dir",
            "is_file",
            "is_relative_to",
            "isdisjoint",
            "join",
            "loads",
            "partition",
            "read_bytes",
            "read_text",
            "replace",
            "resolve",
            "rglob",
            "split",
            "splitlines",
            "strip",
        }:
            return True
        case _:
            return False


def _call_is_tainted(
    call: ast.Call,
    tainted: frozenset[str] | set[str],
    *,
    class_ctx: _ClassTaintContext | None,
) -> bool:
    match call.func:
        case ast.Attribute(value=receiver, attr="get") if call.args:
            if _expr_is_tainted(receiver, tainted, class_ctx=class_ctx) or (
                len(call.args) >= _PAIR_ARGS_COUNT and _expr_is_tainted(call.args[1], tainted, class_ctx=class_ctx)
            ):
                return True
            return _any_expr_tainted((kw.value for kw in call.keywords), tainted, class_ctx=class_ctx)
        case ast.Attribute(value=receiver) if _expr_is_tainted(
            receiver, tainted, class_ctx=class_ctx
        ) or _expr_is_tainted(call.func, tainted, class_ctx=class_ctx):
            return True
        case _:
            return (
                _expr_is_tainted(call.func, tainted, class_ctx=class_ctx)
                or _any_expr_tainted(call.args, tainted, class_ctx=class_ctx)
                or _any_expr_tainted((kw.value for kw in call.keywords), tainted, class_ctx=class_ctx)
            )


def _compute_function_local_bindings(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    module_safe_mark_vars: frozenset[str],
    module_safe_container_vars: frozenset[str],
    local_container_funcs: frozenset[str],
) -> _FunctionLocalBindings:
    candidates = _LocalBindingCandidates(
        marks=dict.fromkeys(module_safe_mark_vars, True),
        plugins={},
        containers=dict.fromkeys(module_safe_container_vars, True),
    )
    for param in _function_param_names(fn, exclude_self=False):
        candidates.marks[param] = False
        candidates.containers[param] = False
    for node in walk_ast(fn):
        _record_local_binding(node, candidates, local_container_funcs)
    return _FunctionLocalBindings(
        frozenset(name for name, ok in candidates.marks.items() if ok),
        frozenset(name for name, ok in candidates.plugins.items() if ok),
        frozenset(name for name, ok in candidates.containers.items() if ok),
    )


def _record_local_binding(
    node: ast.AST, candidates: _LocalBindingCandidates, local_container_funcs: frozenset[str]
) -> None:
    match node:
        case ast.Assign(targets=targets, value=value):
            _record_targets_binding(
                targets,
                candidates,
                mark_ok=_is_safe_pytest_mark_expr(value),
                plugin_ok=_is_safe_pluginmanager_get_plugin(value),
                container_ok=_is_safe_container_expr(value, local_container_funcs),
            )
        case ast.AnnAssign(target=target, value=value):
            _record_targets_binding(
                (target,),
                candidates,
                mark_ok=value is not None and _is_safe_pytest_mark_expr(value),
                plugin_ok=value is not None and _is_safe_pluginmanager_get_plugin(value),
                container_ok=value is not None and _is_safe_container_expr(value, local_container_funcs),
            )
        case ast.For(target=ast.Name(id=name), iter=ast.Tuple(elts=elts) | ast.List(elts=elts)):
            ok = bool(elts) and all(_is_safe_pytest_mark_expr(elt) for elt in elts)
            candidates.marks[name] = candidates.marks.get(name, True) and ok
            candidates.plugins[name] = False
            candidates.containers[name] = False
        case ast.For(target=target) | ast.AsyncFor(target=target):
            _record_targets_binding((target,), candidates, mark_ok=False, plugin_ok=False, container_ok=False)
        case ast.AugAssign(target=target):
            _record_targets_binding((target,), candidates, mark_ok=False, plugin_ok=False, container_ok=True)
        case _:
            pass


def _record_targets_binding(
    targets: Sequence[ast.AST],
    candidates: _LocalBindingCandidates,
    *,
    mark_ok: bool,
    plugin_ok: bool,
    container_ok: bool,
) -> None:
    for target in targets:
        for name in _target_names(target):
            candidates.marks[name] = candidates.marks.get(name, True) and mark_ok
            candidates.plugins[name] = candidates.plugins.get(name, True) and plugin_ok
        if not isinstance(target, ast.Subscript):
            for name in _direct_target_names(target):
                candidates.containers[name] = candidates.containers.get(name, True) and container_ok


def _conftest_node_is_unsafe(node: ast.AST) -> bool:
    return (
        (isinstance(node, ast.alias) and node.name == "*")
        or (isinstance(node, ast.Name) and node.id == "pytestmark")
        or (isinstance(node, ast.ImportFrom) and node.module == "pytest.mark")
        or (isinstance(node, ast.Attribute) and node.attr == "asyncio")
    )


def _is_pytest_hook_name(name: str) -> bool:
    return name.startswith("pytest_") and name.isidentifier() and name not in _NON_HOOK_PYTEST_NAMES


def _is_safe_keywords_membership(node: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> bool:
    match parents.get(node):
        case ast.Compare(
            left=ast.Constant(value=str(text)),
            ops=[ast.In() | ast.NotIn()],
            comparators=[comp],
        ) if comp is node:
            return "asyncio" not in text
        case _:
            return False


def _is_safe_non_asyncio_str(expr: ast.expr) -> bool:
    return isinstance(expr, ast.Constant) and isinstance(expr.value, str) and "asyncio" not in expr.value


def _is_safe_plugin_lookup_call(call: ast.Call) -> bool:
    if len(call.args) == 1 and not call.keywords:
        return _is_safe_non_asyncio_str(call.args[0])
    if not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "name":
        return _is_safe_non_asyncio_str(call.keywords[0].value)
    return False


def _is_safe_pluginmanager_get_plugin(expr: ast.expr) -> bool:
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr == "get_plugin"
        and isinstance(expr.func.value, ast.Attribute)
        and expr.func.value.attr == "pluginmanager"
        and _is_safe_plugin_lookup_call(expr)
    )


def _is_safe_plugin_unregister_call(call: ast.Call, safe_plugin_vars: frozenset[str]) -> bool:
    if len(call.args) == 1 and not call.keywords:
        arg = call.args[0]
        return _is_safe_non_asyncio_str(arg) or (isinstance(arg, ast.Name) and arg.id in safe_plugin_vars)
    if not call.args and len(call.keywords) == 1 and call.keywords[0].arg == "name":
        return _is_safe_non_asyncio_str(call.keywords[0].value)
    return False


def _is_safe_getattr_or_hasattr(call: ast.Call) -> bool:
    if len(call.args) < _PAIR_ARGS_COUNT or call.keywords:
        return False
    attr = call.args[1]
    if not isinstance(attr, ast.Constant) or not isinstance(attr.value, str):
        return False
    return (
        "asyncio" not in attr.value
        and attr.value not in _UNSAFE_DYNAMIC_ATTRS
        and attr.value not in _MARK_READERS
        and attr.value != "add_marker"
    )


def _is_safe_os_read(func: ast.expr) -> bool:
    return ast.unparse(func) in {"os.getenv", "os.environ.get"}


def _option_node_is_mutated_or_escaped(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    if (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del)) or (
        isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del)
    ):
        return True
    parent = parents.get(node)
    if isinstance(parent, ast.Attribute) and parent.value is node:
        if isinstance(parent.ctx, ast.Store | ast.Del):
            return True
        return "asyncio" in parent.attr
    return not isinstance(parent, ast.Attribute)


def _mark_reader_attr_may_read_asyncio(node: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    if not isinstance(parent, ast.Call) or parent.func is not node:
        return True
    match parent:
        case ast.Call(args=[ast.Constant(value=str(name)), *_], keywords=[]):
            return name == "asyncio"
        case ast.Call(args=[], keywords=[ast.keyword(arg="name", value=ast.Constant(value=str(name)))]):
            return name == "asyncio"
        case _:
            return True


def _is_safe_pytest_mark_expr(expr: ast.expr) -> bool:
    target = expr.func if isinstance(expr, ast.Call) else expr
    if (
        not isinstance(target, ast.Attribute)
        or not (
            isinstance(target.value, ast.Attribute)
            and target.value.attr == "mark"
            and isinstance(target.value.value, ast.Name)
            and target.value.value.id == "pytest"
        )
        or target.attr in _EXCLUDED_ASYNC_MARKS
        or (isinstance(expr, ast.Call) and _has_starred_or_kwargs(expr))
    ):
        return False
    return not any(
        (isinstance(child, ast.Constant) and isinstance(child.value, str) and "asyncio" in child.value)
        or (isinstance(child, ast.Attribute) and child.attr in _EXCLUDED_ASYNC_MARKS)
        for child in walk_ast(expr)
    )


def _add_marker_may_affect_async(call: ast.Call, safe_mark_vars: frozenset[str]) -> bool:
    mark = call.args[0] if call.args else _keyword_arg_value(call, "marker")
    match mark:
        case None | ast.Starred():
            return True
        case ast.Name(id=name) if name in safe_mark_vars:
            return False
        case _:
            return not (_is_safe_non_asyncio_str(mark) or _is_safe_pytest_mark_expr(mark))


def _mark_node_is_safe_in_hook(
    node: ast.AST, parents: Mapping[ast.AST, ast.AST], safe_mark_vars: frozenset[str]
) -> bool:
    current = parents.get(node)
    while current is not None:
        match current:
            case ast.Call(func=ast.Attribute(attr="add_marker")):
                return not _add_marker_may_affect_async(current, safe_mark_vars)
            case ast.expr() if _is_safe_pytest_mark_expr(current):
                if _safe_mark_expr_is_bound_safely(current, parents, safe_mark_vars):
                    return True
            case _:
                pass
        current = parents.get(current)
    return False


def _safe_mark_expr_is_bound_safely(
    expr: ast.expr, parents: Mapping[ast.AST, ast.AST], safe_mark_vars: frozenset[str]
) -> bool:
    match parents.get(expr):
        case ast.Assign(targets=targets):
            return all(isinstance(target, ast.Name) and target.id in safe_mark_vars for target in targets)
        case (ast.Tuple() | ast.List()) as container:
            match parents.get(container):
                case ast.For(target=ast.Name(id=name)):
                    return name in safe_mark_vars
                case _:
                    return False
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
