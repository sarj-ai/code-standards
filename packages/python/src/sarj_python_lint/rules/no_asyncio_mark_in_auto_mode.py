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
                "`__init__` or `__new__`. Reports bare `@pytest.mark.asyncio`, `@pytest.mark.asyncio()`, and "
                "`@pytest.mark.asyncio(loop_scope=None)`."
            ),
            (
                "Reports nothing when the test module, an ancestor `conftest.py` up to the configuration, or a "
                "local plugin declared in `pytest_plugins` or `addopts -p` reads or inspects marks "
                "(`get_closest_marker`, `iter_markers`, `iter_markers_with_node`, `own_markers`, `keywords`, "
                "`pytestmark`), attaches an asyncio or unknown mark, mutates `option` or `_inicache`, registers "
                "external plugins via `pluginmanager`, imports/assigns/star-imports `pytest_*` hooks, decorates hooks "
                "with unknown decorators, re-exports unverified fixtures, or defines hooks/fixtures that pass pytest "
                "objects or callbacks to unverified external helpers. Dynamic or unresolvable plugin declarations also "
                "abstain; third-party plugins installed via entry points are not read."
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
            mark for test in collected_tests(context.tree.body) if (mark := _redundant_mark(test, context, runtime))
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


def _redundant_mark(
    test: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext, runtime: RuntimeNames
) -> ast.expr | None:
    if not isinstance(test, ast.AsyncFunctionDef) or _has_attr_reference(test.name, "__test__", context):
        return None
    asyncio_marks: list[ast.expr] = []
    for decorator in test.decorator_list:
        if _is_asyncio_mark(decorator, runtime):
            asyncio_marks.append(decorator)
        elif not _is_plain_mark(decorator, context, runtime):
            return None
    match asyncio_marks:
        case [mark] if _is_noop_asyncio_mark(mark):
            candidate = mark
        case _:
            return None
    owner = context.parents.get(test)
    while isinstance(owner, ast.ClassDef):
        if not _enclosing_class_allows_mark(owner, context, runtime):
            return None
        owner = context.parents.get(owner)
    return candidate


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
        node.attr == attr and isinstance(node.value, ast.Name) and node.value.id == name
        for node in context.nodes(ast.Attribute)
    )


def _class_is_subclassed(owner: ast.ClassDef, context: PythonFileContext) -> bool:
    if context.tree is not None and _tree_subclasses_names(context.tree, frozenset({owner.name}), exclude=owner):
        return True
    return _other_files_subclass_class(owner.name, context)


def _tree_subclasses_names(tree: ast.AST, target_names: frozenset[str], *, exclude: ast.ClassDef | None) -> bool:
    for node in walk_ast(tree):
        match node:
            case ast.ClassDef(bases=bases) if node is not exclude:
                if any(_expr_mentions_any_name(base, target_names) for base in bases):
                    return True
            case ast.Call(func=ast.Name(id="type"), args=args) if len(args) == _TYPE_SUBCLASS_ARGS_COUNT:
                if _expr_mentions_any_name(args[1], target_names):
                    return True
            case _:
                pass
    return False


def _expr_mentions_any_name(expr: ast.AST, target_names: frozenset[str]) -> bool:
    return any(
        (isinstance(child, ast.Name) and child.id in target_names)
        or (isinstance(child, ast.Attribute) and child.attr in target_names)
        for child in walk_ast(expr)
    )


def _other_files_subclass_class(class_name: str, context: PythonFileContext) -> bool:
    origin = context.path.absolute()
    checked: set[Path] = {origin}
    return _dir_files_subclass_class(origin.parent, class_name, checked) or _project_units_subclass_class(
        context, class_name, checked
    )


def _dir_files_subclass_class(base_dir: Path, class_name: str, checked: set[Path]) -> bool:
    if not base_dir.is_dir():
        return False
    for candidate in base_dir.rglob("*.py"):
        if _has_skipped_parent(candidate, base_dir):
            continue
        resolved = candidate.absolute()
        if resolved in checked:
            continue
        checked.add(resolved)
        if _file_subclasses_name(resolved, class_name):
            return True
    return False


def _has_skipped_parent(candidate: Path, base_dir: Path) -> bool:
    return any(part in _SKIP_SCAN_DIRS or part.startswith(".") for part in candidate.relative_to(base_dir).parts[:-1])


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
        case (
            ast.Attribute()
            | ast.Name()
            | ast.Call(args=[], keywords=[])
            | ast.Call(args=[], keywords=[ast.keyword(arg="loop_scope", value=ast.Constant(value=None))])
        ):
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


def _runs_in_auto_mode(context: PythonFileContext, tree: ast.Module) -> bool:
    config = context.session.pytest_config.nearest(context.path)
    visited: set[Path] = set()
    if (
        config is None
        or not config.asyncio_auto
        or config.has_unparsed_addopts
        or not _module_and_plugins_keep_marks(
            context.path.absolute(), tree, context, config, visited, is_conftest=False
        )
    ):
        return False
    config_origin = config.directory / "pyproject.toml"
    for plugin_name in config.addopts_plugins:
        if not _resolved_plugin_keeps_marks(config_origin, plugin_name, context, config, visited):
            return False
    for directory in list(context.path.absolute().parents)[:_MAX_ANCESTORS]:
        if not _keeps_marks(directory / "conftest.py", context, config, visited):
            return False
        if directory == config.directory:
            break
    return True


def _resolved_plugin_keeps_marks(
    origin_path: Path, plugin_name: str, context: PythonFileContext, config: PytestConfig, visited: set[Path]
) -> bool:
    resolved = _resolve_plugin_module(origin_path, plugin_name, context, config)
    if resolved is None or resolved.tree is None:
        return False
    if resolved.path in visited:
        return True
    visited.add(resolved.path)
    return _module_and_plugins_keep_marks(resolved.path, resolved.tree, context, config, visited, is_conftest=True)


def _keeps_marks(conftest: Path, context: PythonFileContext, config: PytestConfig, visited: set[Path]) -> bool:
    if not conftest.is_file():
        return True
    if (tree := _parse_module_file(conftest)) is None:
        return False
    return _module_and_plugins_keep_marks(conftest.absolute(), tree, context, config, visited, is_conftest=True)


def _module_and_plugins_keep_marks(
    origin_path: Path,
    tree: ast.Module,
    context: PythonFileContext,
    config: PytestConfig,
    visited: set[Path],
    *,
    is_conftest: bool,
) -> bool:
    def _resolve_import(module_name: str | None, level: int) -> _ResolvedPlugin | None:
        return _resolve_import_module(origin_path, module_name, level, context, config)

    def _check_resolved(resolved: _ResolvedPlugin) -> bool:
        if resolved.tree is None:
            return False
        if resolved.path in visited:
            return True
        visited.add(resolved.path)
        return _module_and_plugins_keep_marks(resolved.path, resolved.tree, context, config, visited, is_conftest=True)

    analyzer = _ModuleAnalyzer(
        tree,
        is_conftest=is_conftest,
        resolve_import=_resolve_import,
        check_resolved=_check_resolved,
    )
    if analyzer.reads_marks() or (plugins := _declared_pytest_plugins(tree)) is None:
        return False
    return all(
        _resolved_plugin_keeps_marks(origin_path, plugin_name, context, config, visited) for plugin_name in plugins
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
        *_uv_workspace_member_dirs(config.directory),
    ]
    for root in roots:
        target = root.joinpath(*parts)
        for candidate in (target.with_suffix(".py"), target / "__init__.py"):
            if candidate.is_file():
                return _ResolvedPlugin(candidate.absolute(), _parse_module_file(candidate))
    return None


def _uv_workspace_member_dirs(config_directory: Path) -> list[Path]:
    pyproject = config_directory / "pyproject.toml"
    if not pyproject.is_file():
        return []
    try:
        document = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeError, tomllib.TOMLDecodeError:
        return []
    tool = document.get("tool")
    uv_table = tool.get("uv") if is_object_mapping(tool) else None
    workspace = uv_table.get("workspace") if is_object_mapping(uv_table) else None
    members = workspace.get("members") if is_object_mapping(workspace) else None
    if not _is_object_list(members):
        return []
    dirs: list[Path] = []
    for member in members:
        if isinstance(member, str) and not any(ch in member for ch in "*?["):
            member_dir = config_directory / member
            if member_dir.is_dir():
                dirs.append(member_dir)
                src_dir = member_dir / "src"
                if src_dir.is_dir():
                    dirs.append(src_dir)
    return dirs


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


type _VisitedFuncs = frozenset[_CallKey]


class _ModuleAnalyzer:
    def __init__(
        self,
        tree: ast.Module,
        *,
        is_conftest: bool,
        resolve_import: Callable[[str | None, int], _ResolvedPlugin | None],
        check_resolved: Callable[[_ResolvedPlugin], bool],
    ) -> None:
        self._tree = tree
        self._is_conftest = is_conftest
        self._resolve_import = resolve_import
        self._check_resolved = check_resolved
        self._parents = _parent_map(tree)
        self._import_index = ImportIndex.from_tree(tree)
        self._imports: dict[str, _ImportBinding] = {}
        self._dotted_imports: dict[str, _ImportBinding] = {}
        self._fixture_aliases: set[str] = set()
        self._local_funcs: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        self._local_classes: dict[str, ast.ClassDef] = {}
        self._unused_from_imports: list[_ImportBinding] = []
        self._func_bindings_cache: dict[ast.FunctionDef | ast.AsyncFunctionDef, _FunctionLocalBindings] = {}
        self._checked_classes: set[str] = set()
        self._index_module()

    def _index_module(self) -> None:
        used_names = _runtime_loaded_names(self._tree.body)
        counts: dict[str, int] = {}
        candidates_func: dict[str, ast.FunctionDef | ast.AsyncFunctionDef] = {}
        candidates_cls: dict[str, ast.ClassDef] = {}
        for stmt in _iter_runtime_statements(self._tree.body):
            self._index_statement(stmt, counts, used_names, candidates_func, candidates_cls)
        self._finalize_local_definitions(counts, candidates_func, candidates_cls)

    def _index_statement(
        self,
        stmt: ast.stmt,
        counts: dict[str, int],
        used_names: frozenset[str],
        candidates_func: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
        candidates_cls: dict[str, ast.ClassDef],
    ) -> None:
        match stmt:
            case ast.Import():
                self._record_import(stmt, counts)
            case ast.ImportFrom(module=module) if module != "__future__":
                self._record_import_from(stmt, counts, used_names)
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                counts[name] = counts.get(name, 0) + 1
                candidates_func[name] = stmt
            case ast.ClassDef(name=name):
                counts[name] = counts.get(name, 0) + 1
                candidates_cls[name] = stmt
            case ast.Assign(targets=[ast.Name(id=name)], value=value):
                counts[name] = counts.get(name, 0) + 1
                if self._is_fixture_target(value):
                    self._fixture_aliases.add(name)
            case _:
                for name in _statement_assigned_names(stmt):
                    counts[name] = counts.get(name, 0) + 1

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

    def _finalize_local_definitions(
        self,
        counts: Mapping[str, int],
        candidates_func: Mapping[str, ast.FunctionDef | ast.AsyncFunctionDef],
        candidates_cls: Mapping[str, ast.ClassDef],
    ) -> None:
        for name, fn in candidates_func.items():
            if counts.get(name) == 1 and all(self._is_safe_local_func_decorator(dec) for dec in fn.decorator_list):
                self._local_funcs[name] = fn
        for name, cls in candidates_cls.items():
            if counts.get(name) == 1 and not cls.bases and not cls.keywords and not cls.decorator_list:
                self._local_classes[name] = cls

    def reads_marks(self) -> bool:
        if any(self._node_is_unsafe(node) for node in walk_ast(self._tree)) or (
            self._is_conftest and self._has_unsafe_unused_from_import()
        ):
            return True
        return self._has_unsafe_hooks_or_fixtures()

    def _has_unsafe_unused_from_import(self) -> bool:
        return any(not self._resolved_binding_is_safe(binding) for binding in self._unused_from_imports)

    def _resolved_binding_is_safe(self, binding: _ImportBinding) -> bool:
        if binding.module is None:
            return self._resolved_import_is_safe(binding.name, binding.level)
        if binding.from_import:
            submod_name = f"{binding.module}.{binding.name}"
            if (resolved := self._resolve_import(submod_name, binding.level)) is not None:
                return self._check_resolved(resolved)
        return self._resolved_import_is_safe(binding.module, binding.level)

    def _resolved_import_is_safe(self, module_name: str | None, level: int) -> bool:
        if (resolved := self._resolve_import(module_name, level)) is None:
            return False
        return self._check_resolved(resolved)

    def _is_fixture_target(self, expr: ast.expr) -> bool:
        if is_fixture_name(expr, imports=self._import_index) or (
            isinstance(expr, ast.Name) and expr.id in self._fixture_aliases
        ):
            return True
        return self._qualified_name(expr) in {"pytest.fixture", "pytest_asyncio.fixture"}

    def _has_unsafe_hooks_or_fixtures(self) -> bool:
        fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        test_funcs: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
        for stmt in _iter_runtime_statements(self._tree.body):
            if self._collect_or_flag_statement(stmt, fixtures, test_funcs):
                return True
        request_fixtures = _request_carrying_fixtures(fixtures)
        return any(self._request_consumer_is_unsafe(fn, request_fixtures) for fn in (*fixtures, *test_funcs))

    def _collect_or_flag_statement(
        self,
        stmt: ast.stmt,
        fixtures: list[ast.FunctionDef | ast.AsyncFunctionDef],
        test_funcs: list[ast.FunctionDef | ast.AsyncFunctionDef],
    ) -> bool:
        match stmt:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if _is_pytest_hook_name(stmt.name) or self._has_hookimpl_decorator(stmt):
                    return self._hook_function_is_unsafe(stmt)
                if any(self._is_fixture_decorator(dec) for dec in stmt.decorator_list):
                    fixtures.append(stmt)
                elif not self._is_conftest and stmt.name.startswith("test"):
                    test_funcs.append(stmt)
            case ast.ClassDef(name=name) if not self._is_conftest and name.startswith("Test"):
                test_funcs.extend(_collect_test_methods(stmt))
            case _:
                pass
        return False

    def _request_consumer_is_unsafe(
        self, fn: ast.FunctionDef | ast.AsyncFunctionDef, request_fixtures: frozenset[str]
    ) -> bool:
        tainted_params = _function_param_names(fn, exclude_self=False) & request_fixtures
        return bool(tainted_params) and self._function_body_is_unsafe(
            fn,
            tainted_params,
            frozenset({_CallKey(fn.name, tainted_params)}),
            fixture_mode=True,
        )

    def _is_fixture_decorator(self, decorator: ast.expr) -> bool:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        return self._is_fixture_target(target)

    def _hook_function_is_unsafe(self, fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        if fn.name in _UNCONDITIONAL_HOOKS or any(not self._is_safe_hook_decorator(dec) for dec in fn.decorator_list):
            return True
        tainted = _function_param_names(fn, exclude_self=False)
        return self._function_body_is_unsafe(fn, tainted, frozenset({_CallKey(fn.name, tainted)}))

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
            case ast.Constant(value=str(text)):
                return text in _MARK_STRINGS | _ASYNC_OPTION_NAMES or _is_pytest_hook_name(text)
            case _:
                return False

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
            return _FunctionLocalBindings(frozenset(), frozenset())
        if (cached := self._func_bindings_cache.get(fn)) is not None:
            return cached
        bindings = _compute_function_local_bindings(fn)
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
                and not self._resolved_binding_is_safe(binding)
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
    ) -> bool:
        tainted = _propagate_local_taint(fn, initial_tainted, class_ctx=class_ctx)
        bindings = self._local_bindings_for(fn)
        return self._nodes_are_unsafe(
            fn.body,
            tainted,
            bindings,
            visited_funcs,
            fixture_mode=fixture_mode,
            class_ctx=class_ctx,
        )

    def _nodes_are_unsafe(
        self,
        nodes: Iterable[ast.AST],
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool = False,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        for root in nodes:
            for child in walk_ast(root):
                if self._body_child_is_unsafe(
                    child,
                    tainted,
                    bindings,
                    visited_funcs,
                    fixture_mode=fixture_mode,
                    class_ctx=class_ctx,
                ):
                    return True
        return False

    def _body_child_is_unsafe(
        self,
        child: ast.AST,
        tainted: frozenset[str],
        bindings: _FunctionLocalBindings,
        visited_funcs: _VisitedFuncs,
        *,
        fixture_mode: bool = False,
        class_ctx: _ClassTaintContext | None = None,
    ) -> bool:
        match child:
            case ast.Name(id=name) | ast.Attribute(attr=name) if "asyncio" in name or name == "_inicache":
                return True
            case ast.Constant(value=str(text)) if "asyncio" in text:
                return True
            case ast.Attribute(attr="option") | ast.Name(id="option"):
                return _option_node_is_mutated_or_escaped(child, self._parents)
            case ast.Name(id="mark") | ast.Attribute(attr="mark") if not fixture_mode:
                return not _mark_node_is_safe_in_hook(child, self._parents, bindings.safe_mark_vars)
            case ast.Call():
                return not self._hook_call_is_safe(
                    child,
                    tainted,
                    bindings,
                    visited_funcs,
                    fixture_mode=fixture_mode,
                    class_ctx=class_ctx,
                )
            case _:
                return False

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
                key_expr = _keyword_arg_value(call, "key")
                if key_expr is not None and _any_expr_tainted(call.args, tainted, class_ctx=class_ctx):
                    return not self._callback_expr_is_safe(
                        key_expr, tainted, bindings, visited_funcs, class_ctx=class_ctx
                    )
            case ast.Name(id="map" | "filter") if len(call.args) >= _PAIR_ARGS_COUNT:
                if _any_expr_tainted(call.args[1:], tainted, class_ctx=class_ctx):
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
                    tainted | _arguments_param_names(args, exclude_self=False),
                    bindings,
                    visited_funcs,
                    class_ctx=class_ctx,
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
            case ast.Attribute(attr=attr) if (
                attr in _SAFE_PURE_METHODS and self._root_import_binding(expr.value) is None
            ):
                return True
            case _:
                return False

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
        if _is_unknown_self_method(func, class_ctx):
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
        if self._is_always_safe_attr_call(call, func, receiver_is_external=receiver_is_external):
            return True
        return self._external_call_is_safe(
            call,
            tainted,
            visited_funcs,
            fixture_mode=fixture_mode,
            class_ctx=class_ctx,
        )

    def _is_always_safe_attr_call(self, call: ast.Call, func: ast.Attribute, *, receiver_is_external: bool) -> bool:
        attr = func.attr
        if attr in {"get_verbosity", "getbasetemp"} or (
            (attr == "sort" or attr in _SAFE_PURE_METHODS) and not receiver_is_external
        ):
            return True
        return (
            (attr == "pytest_deselected" and isinstance(func.value, ast.Attribute) and func.value.attr == "hook")
            or self._qualified_name(func) == "pytest.UsageError"
            or _is_safe_pytest_mark_expr(call)
        )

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
            return binding is not None and self._resolved_binding_is_safe(binding)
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
        key_expr = _keyword_arg_value(call, "key")
        if key_expr is not None and not self._callback_expr_is_safe(
            key_expr, tainted, empty_bindings, visited_funcs, class_ctx=class_ctx
        ):
            return False
        for arg in [*call.args, *(kw.value for kw in call.keywords if kw.arg != "key")]:
            arg_binding = self._root_import_binding(arg)
            if (
                arg_binding is not None
                and not self._is_safe_stdlib_binding(arg_binding)
                and not self._resolved_binding_is_safe(arg_binding)
            ):
                return False
        return True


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


def _request_carrying_fixtures(fixtures: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]) -> frozenset[str]:
    carrying: set[str] = {"request", "pytestconfig"}
    changed = True
    while changed:
        changed = False
        for fn in fixtures:
            exposed = _fixture_exposed_name(fn)
            if exposed in carrying:
                continue
            tainted_params = _function_param_names(fn, exclude_self=False) & carrying
            if not tainted_params:
                continue
            tainted = _propagate_local_taint(fn, frozenset(tainted_params))
            if any(
                (
                    isinstance(node, ast.Return | ast.Yield)
                    and node.value is not None
                    and _expr_is_tainted(node.value, tainted)
                )
                for node in walk_ast(fn)
            ):
                carrying.add(exposed)
                changed = True
    return frozenset(carrying)


def _fixture_exposed_name(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    for dec in fn.decorator_list:
        if isinstance(dec, ast.Call):
            for kw in dec.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    return kw.value.value
    return fn.name


def _collect_test_methods(cls: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        member
        for member in _iter_runtime_statements(cls.body)
        if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name.startswith("test")
    ]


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


def _tainted_self_attrs_in_method(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    if (self_name := _first_param_name(fn)) is None:
        return set()
    tainted = _propagate_local_taint(fn, _function_param_names(fn, exclude_self=True))
    found: set[str] = set()
    for node in walk_ast(fn):
        found.update(_node_tainted_self_attrs(node, self_name, tainted))
    return found


def _node_tainted_self_attrs(node: ast.AST, self_name: str, tainted: frozenset[str]) -> list[str]:
    match node:
        case ast.Assign(targets=targets, value=value) if _expr_is_tainted(value, tainted):
            return [
                target.attr
                for target in targets
                if isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == self_name
            ]
        case ast.AnnAssign(target=ast.Attribute(value=ast.Name(id=owner), attr=attr), value=ast.expr() as value) if (
            owner == self_name and _expr_is_tainted(value, tainted)
        ):
            return [attr]
        case ast.Call(
            func=ast.Attribute(value=ast.Attribute(value=ast.Name(id=owner), attr=attr), attr=method_name)
        ) if (
            owner == self_name
            and method_name in {"append", "extend", "add", "update", "setdefault"}
            and _any_expr_tainted(node.args, tainted)
        ):
            return [attr]
        case _:
            return []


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
    return [node.id for node in walk_ast(target) if isinstance(node, ast.Name)]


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
    class_ctx: _ClassTaintContext | None = None,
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
    class_ctx: _ClassTaintContext | None = None,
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
            transfer = _taint_transfer(node)
            if (
                transfer is not None
                and _expr_is_tainted(transfer.source, tainted, class_ctx=class_ctx)
                and _record_tainted_targets(transfer.targets, tainted)
            ):
                changed = True
    return frozenset(tainted)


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
    class_ctx: _ClassTaintContext | None = None,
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
    class_ctx: _ClassTaintContext | None = None,
) -> bool:
    match call.func:
        case ast.Attribute(value=receiver, attr="get") if call.args:
            if _expr_is_tainted(receiver, tainted, class_ctx=class_ctx) or (
                len(call.args) >= _PAIR_ARGS_COUNT and _expr_is_tainted(call.args[1], tainted, class_ctx=class_ctx)
            ):
                return True
            return _any_expr_tainted((kw.value for kw in call.keywords), tainted, class_ctx=class_ctx)
        case ast.Attribute(value=receiver) if _expr_is_tainted(receiver, tainted, class_ctx=class_ctx):
            return True
        case _:
            return _any_expr_tainted(call.args, tainted, class_ctx=class_ctx) or _any_expr_tainted(
                (kw.value for kw in call.keywords), tainted, class_ctx=class_ctx
            )


def _compute_function_local_bindings(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> _FunctionLocalBindings:
    mark_candidates: dict[str, bool] = {}
    plugin_candidates: dict[str, bool] = {}
    for node in walk_ast(fn):
        _record_local_binding(node, mark_candidates, plugin_candidates)
    return _FunctionLocalBindings(
        frozenset(name for name, ok in mark_candidates.items() if ok),
        frozenset(name for name, ok in plugin_candidates.items() if ok),
    )


def _record_local_binding(node: ast.AST, mark_candidates: dict[str, bool], plugin_candidates: dict[str, bool]) -> None:
    match node:
        case ast.Assign(targets=targets, value=value):
            _record_targets_binding(
                targets,
                mark_candidates,
                plugin_candidates,
                mark_ok=_is_safe_pytest_mark_expr(value),
                plugin_ok=_is_safe_pluginmanager_get_plugin(value),
            )
        case ast.AnnAssign(target=target, value=value):
            _record_targets_binding(
                (target,),
                mark_candidates,
                plugin_candidates,
                mark_ok=value is not None and _is_safe_pytest_mark_expr(value),
                plugin_ok=value is not None and _is_safe_pluginmanager_get_plugin(value),
            )
        case ast.For(target=ast.Name(id=name), iter=ast.Tuple(elts=elts) | ast.List(elts=elts)):
            ok = bool(elts) and all(_is_safe_pytest_mark_expr(elt) for elt in elts)
            mark_candidates[name] = mark_candidates.get(name, True) and ok
            plugin_candidates[name] = False
        case ast.For(target=target) | ast.AsyncFor(target=target) | ast.AugAssign(target=target):
            _record_targets_binding((target,), mark_candidates, plugin_candidates, mark_ok=False, plugin_ok=False)
        case _:
            pass


def _record_targets_binding(
    targets: Sequence[ast.AST],
    mark_candidates: dict[str, bool],
    plugin_candidates: dict[str, bool],
    *,
    mark_ok: bool,
    plugin_ok: bool,
) -> None:
    for target in targets:
        for name in _target_names(target):
            mark_candidates[name] = mark_candidates.get(name, True) and mark_ok
            plugin_candidates[name] = plugin_candidates.get(name, True) and plugin_ok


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


def _add_marker_may_affect_async(call: ast.Call, safe_mark_vars: frozenset[str] = frozenset()) -> bool:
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
