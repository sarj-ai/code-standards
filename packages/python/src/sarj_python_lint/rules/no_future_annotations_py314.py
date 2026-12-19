import ast
import builtins
from dataclasses import dataclass
from fnmatch import fnmatchcase
from io import StringIO
from pathlib import Path, PurePosixPath
import re
import tomllib
from typing import TYPE_CHECKING, Final, TypeGuard, final, override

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
from sarj_python_lint.rules._imports import target_names
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PY314_FLOOR: Final = (3, 14)
_MIN_DOCSTRING_PROMOTION_BODY: Final = 2
_CODING_COOKIE_MAX_LINE: Final = 2
_CODING_COOKIE_PROMOTED_INDEX: Final = 2
_LOWER_BOUND_CLAUSE: Final = re.compile(r"^(>=|>|==|~=|===)\s*(\d+)\.(\d+)(?:\.(\d+|\*))?(\.\*)?$")
_RUFF_TARGET: Final = re.compile(r"^py3(\d+)$")
_CODING_COOKIE_RE: Final = re.compile(rb"^[ \t\f]*#.*?coding[:=][ \t]*([-_.a-zA-Z0-9]+)")
_BUILTIN_NAMES: Final = frozenset(dir(builtins))
_ANNOTATION_INTROSPECTION_NAMES: Final = frozenset(
    {"__annotations__", "get_type_hints", "get_annotations", "annotationlib"}
)


@dataclass(frozen=True, slots=True)
class _Project:
    root: Path
    requires_py314: bool
    older_targets: tuple[str, ...]


_PYPROJECT_314 = '[project]\nname = "app"\nversion = "0.1.0"\nrequires-python = ">=3.14"\n'
_BAD_EXAMPLE = """\
from __future__ import annotations


def greet(name: str) -> str:
    return f"Hello, {name}"
"""
_GOOD_EXAMPLE = """\
def greet(name: str) -> str:
    return f"Hello, {name}"
"""
_FIXED_EXAMPLE = "\n\n" + _GOOD_EXAMPLE


@final
class NoFutureAnnotationsPy314(Rule):
    id = "no-future-annotations-py314"
    code = "SARJ714"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Drop obsolete `from __future__ import annotations` in Python 3.14+ projects.",
        rationale=(
            "Python 3.14 implements PEP 649 deferred evaluation of annotations natively. Keeping "
            "`from __future__ import annotations` turns annotations back into strings (PEP 563), which "
            "degrades runtime annotation inspection in Pydantic and FastAPI and forces `eval()` fallbacks."
        ),
        remediation=(
            "Remove `from __future__ import annotations` and import any runtime-inspected types outside "
            "`if TYPE_CHECKING:`."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports `from __future__ import annotations` only when the nearest enclosing `pyproject.toml` "
                "declares `[project].requires-python` with a lower bound of Python 3.14 or newer (`>=3.14`, "
                "`~=3.14`, `==3.14.*`, `>=3.15`, etc.)."
            ),
            (
                "Files without an enclosing `pyproject.toml`, or whose project supports Python <3.14 (such as "
                "`>=3.10` through `>=3.13`), are not reported."
            ),
            (
                "Files that the project's `[tool.ruff] per-file-target-version` pins below `py314` are not reported; "
                "patterns match paths relative to the `pyproject.toml` directory or the repository root."
            ),
            "Tests, test-support modules, and generated files are excluded.",
            (
                "Safe autofix removes only a standalone single-line `from __future__ import annotations` statement "
                "without aliases, comments, or semicolon neighbors, and bails out when the module contains an "
                "`if TYPE_CHECKING:` block, references `annotations`, `__annotations__`, `get_type_hints`, "
                "`get_annotations`, or `annotationlib`, would promote a following string literal into `__doc__`, "
                "or uses any annotation identifier that is not an unshadowed builtin, an unshadowed enclosing PEP 695 "
                "type parameter, or unconditionally bound at module top-level on an earlier line."
            ),
        ),
        examples={
            "future-annotations-in-py314-project": RuleExample(
                title="A Python 3.14+ module keeps obsolete future annotations",
                outcome=ExampleOutcome.MATCH,
                files={"pyproject.toml": _PYPROJECT_314, "app/greet.py": _BAD_EXAMPLE},
                focus_path="app/greet.py",
                expected_count=1,
                public=True,
                fixed_files={"app/greet.py": _FIXED_EXAMPLE},
            ),
            "native-pep649-in-py314-project": RuleExample(
                title="A Python 3.14+ module relies on PEP 649 directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"pyproject.toml": _PYPROJECT_314, "app/greet.py": _GOOD_EXAMPLE},
                focus_path="app/greet.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._projects: dict[Path, _Project | None] = {}

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            _should_skip_context(context)
            or context.tree is None
            or (future_node := _find_future_annotations(context.tree)) is None
            or context.suppressions.is_suppressed(future_node.lineno, self.code)
            or not self._requires_py314(context.path)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                future_node.lineno,
                future_node.col_offset + 1,
                self.code,
                (
                    "Remove obsolete `from __future__ import annotations`: this project targets Python 3.14+ "
                    "(PEP 649 defers annotations natively)."
                ),
                severity=Severity.ERROR,
                fixes=_build_fix(future_node, context.tree, context),
            )
        ]

    def _requires_py314(self, path: Path) -> bool:
        resolved = path.resolve()
        directory = resolved.parent
        if directory not in self._projects:
            self._projects[directory] = _nearest_project(directory)
        project = self._projects[directory]
        return (
            project is not None
            and project.requires_py314
            and not any(_matches(resolved, pattern, project.root) for pattern in project.older_targets)
        )


def _should_skip_context(context: PythonFileContext) -> bool:
    return (
        "__future__" not in context.symbol_source
        or context.generated
        or is_test_path(context.path)
        or is_test_support_path(context.path)
    )


def _find_future_annotations(tree: ast.Module) -> ast.ImportFrom | None:
    for statement in tree.body:
        match statement:
            case ast.ImportFrom(module="__future__", level=0, names=aliases):
                if any(alias.name == "annotations" for alias in aliases):
                    return statement
            case _:
                pass
    return None


def _build_fix(future_node: ast.ImportFrom, tree: ast.Module, context: PythonFileContext) -> tuple[Fix, ...]:
    physical_lines = StringIO(context.source, newline="").readlines()
    if (
        not _is_standalone_single_line_future(future_node, physical_lines, context)
        or _would_promote_docstring(future_node, tree)
        or _has_type_checking_block(context)
        or _has_annotation_introspection_or_name_ref(context)
        or not _annotations_are_statically_bound(tree, context)
    ):
        return ()
    edit = _delete_line_edit(future_node.lineno, physical_lines)
    return (
        Fix(
            "Remove obsolete `from __future__ import annotations`",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            (edit,),
        ),
    )


def _is_standalone_single_line_future(
    future_node: ast.ImportFrom,
    physical_lines: Sequence[str],
    context: PythonFileContext,
) -> bool:
    if not _is_single_line_annotations_import(future_node) or future_node.end_col_offset is None:
        return False
    line_index = future_node.lineno - 1
    if (future_node.lineno == 1 and context.source.startswith("\ufeff")) or not 0 <= line_index < len(physical_lines):
        return False
    comments = comment_line_numbers(context.source)
    if (
        future_node.lineno in comments
        or _has_preceding_continuation(line_index, physical_lines, comments)
        or _would_promote_coding_cookie(future_node.lineno, physical_lines)
    ):
        return False
    raw_body = physical_lines[line_index].encode("utf-8").rstrip(b"\r\n")
    return not raw_body[: future_node.col_offset].strip() and not raw_body[future_node.end_col_offset :].strip()


def _is_single_line_annotations_import(future_node: ast.ImportFrom) -> bool:
    return (
        len(future_node.names) == 1
        and future_node.names[0].name == "annotations"
        and future_node.names[0].asname is None
        and future_node.end_lineno == future_node.lineno
    )


def _has_preceding_continuation(line_index: int, physical_lines: Sequence[str], comments: frozenset[int]) -> bool:
    return (
        line_index > 0 and line_index not in comments and physical_lines[line_index - 1].rstrip("\r\n").endswith("\\")
    )


def _would_promote_coding_cookie(lineno: int, physical_lines: Sequence[str]) -> bool:
    return (
        lineno <= _CODING_COOKIE_MAX_LINE
        and len(physical_lines) > _CODING_COOKIE_PROMOTED_INDEX
        and _CODING_COOKIE_RE.match(physical_lines[_CODING_COOKIE_PROMOTED_INDEX].encode("utf-8")) is not None
    )


def _would_promote_docstring(future_node: ast.ImportFrom, tree: ast.Module) -> bool:
    return (
        len(tree.body) >= _MIN_DOCSTRING_PROMOTION_BODY
        and tree.body[0] is future_node
        and isinstance(tree.body[1], ast.Expr)
        and isinstance(tree.body[1].value, ast.Constant)
        and isinstance(tree.body[1].value.value, str)
    )


def _has_type_checking_block(context: PythonFileContext) -> bool:
    tc_names = {"TYPE_CHECKING"}
    for imp in context.nodes(ast.ImportFrom):
        for alias in imp.names:
            if alias.name == "TYPE_CHECKING" and alias.asname is not None:
                tc_names.add(alias.asname)
    for branch in context.nodes(ast.If):
        if any(
            (isinstance(node, ast.Name) and node.id in tc_names)
            or (isinstance(node, ast.Attribute) and node.attr == "TYPE_CHECKING")
            for node in walk_ast(branch.test)
        ):
            return True
    return False


def _has_annotation_introspection_or_name_ref(context: PythonFileContext) -> bool:
    return any(
        _node_references_annotation_introspection(node)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Import, ast.ImportFrom, ast.Constant)
    )


def _node_references_annotation_introspection(node: ast.AST) -> bool:
    match node:
        case ast.Name(id=name):
            return name == "annotations" or name in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Attribute(attr=attr):
            return attr in _ANNOTATION_INTROSPECTION_NAMES
        case ast.Import(names=aliases):
            return _aliases_reference_introspection(aliases)
        case ast.ImportFrom(module=module, names=aliases):
            return (
                module is not None and module.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
            ) or _aliases_reference_introspection(aliases)
        case ast.Constant(value=str() as text):
            return text in _ANNOTATION_INTROSPECTION_NAMES
        case _:
            return False


def _aliases_reference_introspection(aliases: Sequence[ast.alias]) -> bool:
    return any(
        alias.name.partition(".")[0] in _ANNOTATION_INTROSPECTION_NAMES
        or alias.name in _ANNOTATION_INTROSPECTION_NAMES
        or alias.asname in _ANNOTATION_INTROSPECTION_NAMES
        for alias in aliases
    )


def _annotations_are_statically_bound(tree: ast.Module, context: PythonFileContext) -> bool:
    top_level_bindings = _top_level_binding_end_lines(tree, context)
    all_imported_names = _all_imported_names(context)
    for annotation in _iter_annotations(context):
        for node in walk_ast(annotation):
            if (
                not isinstance(node, ast.Name)
                or _is_unshadowed_builtin(node.id, context, all_imported_names)
                or _is_bound_by_enclosing_type_param(node, context)
            ):
                continue
            bound_end_line = top_level_bindings.get(node.id)
            if (
                bound_end_line is None
                or bound_end_line >= node.lineno
                or _is_shadowed_in_enclosing_scope(node, context)
            ):
                return False
    return True


def _iter_annotations(context: PythonFileContext) -> Iterator[ast.expr]:
    for argument in context.nodes(ast.arg):
        if argument.annotation is not None:
            yield argument.annotation
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.returns is not None:
            yield function.returns
    for annotated in context.nodes(ast.AnnAssign):
        yield annotated.annotation


def _is_unshadowed_builtin(
    name: str,
    context: PythonFileContext,
    all_imported_names: frozenset[str],
) -> bool:
    return (
        name in _BUILTIN_NAMES
        and not context.has_wildcard_import
        and context.imports.builtin_is_unshadowed(name)
        and name not in all_imported_names
        and name not in context.type_parameter_names
    )


def _top_level_binding_end_lines(tree: ast.Module, context: PythonFileContext) -> dict[str, int]:
    deleted = {node.id for node in context.nodes(ast.Name) if isinstance(node.ctx, ast.Del)}
    bindings: dict[str, int] = {}
    for statement in tree.body:
        end_line = statement.end_lineno or statement.lineno
        for name in _unconditional_statement_bindings(statement):
            if name not in deleted:
                bindings.setdefault(name, end_line)
    return bindings


def _unconditional_statement_bindings(statement: ast.stmt) -> frozenset[str]:
    match statement:
        case ast.Import(names=aliases):
            return frozenset(alias.asname or alias.name.partition(".")[0] for alias in aliases)
        case ast.ImportFrom(module=module, names=aliases) if module != "__future__":
            return frozenset(alias.asname or alias.name for alias in aliases if alias.name != "*")
        case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return frozenset({name})
        case ast.TypeAlias(name=ast.Name(id=name)):
            return frozenset({name})
        case ast.Assign(targets=targets):
            return frozenset(name for target in targets for name in target_names(target))
        case ast.AnnAssign(target=target, value=value) if value is not None:
            return frozenset(target_names(target))
        case _:
            return frozenset()


def _all_imported_names(context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    for node in context.nodes(ast.Import):
        names.update(alias.asname or alias.name.partition(".")[0] for alias in node.names)
    for node in context.nodes(ast.ImportFrom):
        if node.module == "__future__":
            continue
        names.update(alias.asname or alias.name for alias in node.names if alias.name != "*")
    return frozenset(names)


def _is_bound_by_enclosing_type_param(name_node: ast.Name, context: PythonFileContext) -> bool:
    name = name_node.id
    if name in _BUILTIN_NAMES:
        return False
    child: ast.AST = name_node
    parent = context.parents.get(child)
    while parent is not None:
        match parent:
            case ast.ClassDef():
                if name in _direct_scope_bindings(parent.body):
                    return False
                if name in _type_param_names(parent):
                    return True
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if child in parent.body and name in _function_local_bindings(parent):
                    return False
                if name in _type_param_names(parent):
                    return True
            case _:
                pass
        child = parent
        parent = context.parents.get(child)
    return False


def _is_shadowed_in_enclosing_scope(name_node: ast.Name, context: PythonFileContext) -> bool:
    name = name_node.id
    child: ast.AST = name_node
    parent = context.parents.get(child)
    while parent is not None:
        match parent:
            case ast.ClassDef():
                if name in _type_param_names(parent) or name in _direct_scope_bindings(parent.body):
                    return True
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                if name in _type_param_names(parent) or (
                    child in parent.body and name in _function_local_bindings(parent)
                ):
                    return True
            case _:
                pass
        child = parent
        parent = context.parents.get(child)
    return False


def _type_param_names(owner: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    return frozenset(
        parameter.name
        for parameter in owner.type_params
        if isinstance(parameter, (ast.TypeVar, ast.ParamSpec, ast.TypeVarTuple))
    )


def _direct_scope_bindings(statements: Sequence[ast.stmt]) -> frozenset[str]:
    names: set[str] = set()
    pending: list[ast.AST] = list(statements)
    while pending:
        node = pending.pop()
        match node:
            case ast.ClassDef(name=name) | ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
                names.add(name)
                continue
            case ast.Lambda() | ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                continue
            case ast.Import(names=aliases):
                names.update(alias.asname or alias.name.partition(".")[0] for alias in aliases)
                continue
            case ast.ImportFrom(names=aliases):
                names.update(alias.asname or alias.name for alias in aliases if alias.name != "*")
                continue
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                names.add(name)
            case (
                ast.ExceptHandler(name=str() as name)
                | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name)
                | ast.MatchMapping(rest=str() as name)
            ):
                names.add(name)
            case _:
                pass
        pending.extend(ast.iter_child_nodes(node))
    return frozenset(names)


def _function_local_bindings(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    args = function.args
    params = {
        argument.arg
        for argument in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
        if argument is not None
    }
    return frozenset(params | _direct_scope_bindings(function.body))


def _delete_line_edit(lineno: int, physical_lines: Sequence[str]) -> TextEdit:
    line = physical_lines[lineno - 1]
    if line.endswith(("\n", "\r")):
        return TextEdit(lineno, 1, lineno + 1, 1, "")
    return TextEdit(lineno, 1, lineno, len(line.encode("utf-8")) + 1, "")


def _nearest_project(directory: Path) -> _Project | None:
    for candidate in (directory, *directory.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            return _read_project(pyproject)
        if (candidate / ".git").exists():
            return None
    return None


def _read_project(pyproject: Path) -> _Project | None:
    try:
        parsed: dict[str, object] = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except OSError, UnicodeDecodeError, tomllib.TOMLDecodeError:
        return None
    match parsed:
        case {"project": {"requires-python": str() as spec}}:
            requires_py314 = _specifier_requires_py314(spec)
        case _:
            requires_py314 = False
    tool = parsed.get("tool")
    ruff = tool.get("ruff") if _is_toml_table(tool) else None
    targets = ruff.get("per-file-target-version") if _is_toml_table(ruff) else None
    older = (
        tuple(
            pattern
            for pattern, target in targets.items()
            if isinstance(pattern, str)
            and isinstance(target, str)
            and (version := _RUFF_TARGET.match(target)) is not None
            and int(version.group(1)) < _PY314_FLOOR[1]
        )
        if _is_toml_table(targets)
        else ()
    )
    return _Project(root=pyproject.parent, requires_py314=requires_py314, older_targets=older)


def _matches(path: Path, pattern: str, project_root: Path) -> bool:
    bases = [project_root, *(parent for parent in project_root.parents if (parent / ".git").exists())]
    relatives = [PurePosixPath(path.relative_to(base).as_posix()) for base in bases if path.is_relative_to(base)]
    if "/" not in pattern:
        return any(relative.name == pattern or relative.full_match(f"**/{pattern}") for relative in relatives)
    return any(relative.full_match(pattern) or fnmatchcase(relative.as_posix(), pattern) for relative in relatives)


def _specifier_requires_py314(spec: str) -> bool:
    clauses = [stripped for part in spec.split(",") if (stripped := part.strip())]
    if not clauses:
        return False
    for clause in clauses:
        if (matched := _LOWER_BOUND_CLAUSE.match(clause)) is None:
            continue
        operator, major_text, minor_text = matched.group(1), matched.group(2), matched.group(3)
        version = (int(major_text), int(minor_text))
        if (operator == ">" and version >= (3, 13)) or (
            operator in {">=", "==", "~=", "==="} and version >= _PY314_FLOOR
        ):
            return True
    return False


def _is_toml_table(value: object) -> TypeGuard[dict[object, object]]:
    return isinstance(value, dict)
