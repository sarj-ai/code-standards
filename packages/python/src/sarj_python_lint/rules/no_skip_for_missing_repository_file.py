import ast
from itertools import chain
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_names import enclosing_scope
from sarj_python_lint.rules._ignored_files import is_ignored
from sarj_python_lint.rules._paths import checkout_root
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Sequence

    from sarj_python_lint._file_context import PythonFileContext


_CHECKS: Final = frozenset({"exists", "is_file", "is_dir"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_CI: Final = frozenset({"CI", "GITHUB_ACTIONS"})
_MAX_ANCESTORS: Final = 40
_MAX_CASES: Final = 50
_PATH: Final = "tests/test_limits.py"
_TEST: Final = """\
from pathlib import Path

import pytest

LIMITS = Path(__file__).parents[1] / "{folder}" / "limits.json"


def test_documented_limit():
    if not LIMITS.exists():
        pytest.skip("limits.json is missing")
    assert '"max_items": 50' in LIMITS.read_text()
"""


@final
class NoSkipForMissingRepositoryFile(Rule):
    id = "no-skip-for-missing-repository-file"
    code = "SARJ848"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Don't skip a test because a file of its own repository is missing.",
        rationale=(
            "A committed file is missing only after somebody moved, renamed or deleted it. That is what a test which "
            "reads it should report, but the guard turns the test off and the run stays green."
        ),
        remediation=(
            "Remove the file check, so that a missing file fails the test. Only if a build or a download creates the "
            "file, list it in `.gitignore` instead; the rule then accepts the check."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports `pytest.skip()` as the only statement under an `if`, and `pytest.mark.skipif`, when "
                "`exists()`, `is_file()` or `is_dir()` is false for a pathlib path built from `__file__`, constants "
                "and parameters with literal `pytest.mark.parametrize` values, of which it reads the first 50. Other "
                "paths stay silent, including `os.path`, `glob` and paths returned by a helper; so does a check whose "
                "result is first stored in a variable."
            ),
            (
                "Doesn't look whether the file exists. It takes a file as committed unless a `.gitignore` between the "
                "repository root and the file ignores it, it lies in `.git` or a usual build, cache or dependency "
                "folder, or its suffix is one of model weights. A generated file that `.gitignore` doesn't list is "
                "reported, and so is a file in a Git submodule. Where the tests really run without the rest of the "
                "repository, suppress the finding and say so."
            ),
            (
                "Stays silent when the module mentions `CI` or `GITHUB_ACTIONS`, or checks the same file anywhere "
                "else, because such modules often fail in CI already. A guard inside another `if` is silent too."
            ),
        ),
        examples={
            "committed-file": RuleExample(
                title="Moving the documentation turns the test off",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _TEST.format(folder="docs")},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "built-file": RuleExample(
                title="A build creates the file",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _TEST.format(folder="dist")},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or "__file__" not in context.symbol_source or _knows_ci(context):
            return []
        try:
            missing = _Guards(context).missing_files()
        except RecursionError:
            return []
        return [
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                f"This skips the test when `{file}` is missing, so moving or renaming that file turns the test off "
                "while the run stays green. Remove this file check and let the test fail. Only if a build or download "
                "creates the file, list it in `.gitignore` instead.",
                severity=Severity.WARNING,
            )
            for call, file in missing.items()
            if not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _knows_ci(context: PythonFileContext) -> bool:
    return any(node.value in _CI for node in context.nodes(ast.Constant) if isinstance(node.value, str)) or any(
        node.id in _CI for node in context.nodes(ast.Name)
    )


@final
class _Guards:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._names = RuntimeNames(context)
        self._file = context.path.resolve()
        self._root = checkout_root(self._file, max_ancestors=_MAX_ANCESTORS) or Path(self._file.anchor)
        self._values: Sequence[dict[ast.expr, Path | str | None]] = [{} for _ in range(_MAX_CASES)]

    def missing_files(self) -> dict[ast.Call, str]:
        guards = {call: paths for call in self._context.nodes(ast.Call) if (paths := self._guarded(call))}
        guarded = frozenset(chain.from_iterable(guards.values()))
        checked_elsewhere = {
            self._committed(node.value)
            for node in self._context.nodes(ast.Attribute)
            if guards and node.attr in _CHECKS and node.value not in guarded
        }
        return {
            call: file
            for call, paths in guards.items()
            if (file := next(filter(None, map(self._committed, paths)), None)) and file not in checked_elsewhere
        }

    def _guarded(self, call: ast.Call) -> Sequence[ast.expr]:
        match self._names.qualified(call.func), call.args:
            case "pytest.skip", _:
                return self._skip_condition(call)
            case "pytest.mark.skipif", [condition, *_]:
                return _missing(condition, when=True)
            case _:
                return ()

    def _skip_condition(self, call: ast.Call) -> Sequence[ast.expr]:
        parents = self._context.parents
        statement = parents.get(call)
        guard = None if statement is None else parents.get(statement)
        if not isinstance(guard, ast.If) or isinstance(enclosing_scope(parents, guard, (ast.If, *_FUNCTIONS)), ast.If):
            return ()
        if guard.body == [statement]:
            return _missing(guard.test, when=True)
        return _missing(guard.test, when=False) if guard.orelse == [statement] else ()

    def _committed(self, expression: ast.expr) -> str | None:
        files = [
            self._repository_file(value)
            for value in dict.fromkeys(self._value(expression, case) for case in range(_MAX_CASES))
        ]
        return None if None in files else files[0]

    def _repository_file(self, value: Path | str | None) -> str | None:
        if not isinstance(value, Path):
            return None
        target = Path(os.path.normpath(value))
        if not str(target).isprintable() or self._root not in target.parents or is_ignored(target, self._root):
            return None
        return target.relative_to(self._root).as_posix()

    def _value(self, node: ast.expr, case: int) -> Path | str | None:
        values = self._values[case]
        if node not in values:
            values[node] = None
            values[node] = self._evaluate(node, case)
        return values[node]

    def _evaluate(self, node: ast.expr, case: int) -> Path | str | None:
        match node:
            case ast.Constant(value=str() as text):
                return text
            case ast.Name(id="__file__") if self._names.builtin(node):
                return self._file
            case ast.Name():
                value = self._names.assigned_value(node) or self._parameter_value(node, case)
                return None if value is None else self._value(value, case)
            case ast.Attribute(value=base, attr="parent"):
                return self._joined(base, [], case, up=1)
            case ast.Subscript(
                value=ast.Attribute(value=base, attr="parents"), slice=ast.Constant(value=int() as index)
            ):
                return self._joined(base, [], case, up=index + 1)
            case ast.BinOp(left=base, op=ast.Div(), right=part):
                return self._joined(base, [part], case)
            case ast.Call(func=ast.Attribute(value=base, attr="joinpath"), args=parts, keywords=[]):
                return self._joined(base, parts, case)
            case ast.Call(func=ast.Attribute(value=base, attr="resolve" | "absolute"), args=[]):
                return self._joined(base, [], case)
            case ast.Call(func=function, args=[base], keywords=[]) if self._names.qualified(function) == "pathlib.Path":
                return self._joined(base, [], case)
            case _:
                return None

    def _joined(self, base: ast.expr, parts: Sequence[ast.expr], case: int, *, up: int = 0) -> Path | None:
        path = self._value(base, case)
        names = [name for part in parts if (name := self._value(part, case)) is not None]
        if not isinstance(path, Path) or len(names) != len(parts) or up > len(path.parents):
            return None
        return (path.parents[up - 1] if up else path).joinpath(*names)

    def _parameter_value(self, name: ast.Name, case: int) -> ast.expr | None:
        match self._names.declarations(name):
            case [ast.arg() as parameter]:
                function = enclosing_scope(self._context.parents, parameter, _FUNCTIONS)
            case _:
                return None
        for decorator in function.decorator_list if isinstance(function, _FUNCTIONS) else ():
            match decorator:
                case ast.Call(func=mark, args=[declared, ast.List(elts=rows) | ast.Tuple(elts=rows)], keywords=options):
                    names = _parameter_names(declared)
                    if (
                        rows
                        and name.id in names
                        and self._names.qualified(mark) == "pytest.mark.parametrize"
                        and all(option.arg == "ids" for option in options)
                    ):
                        values = self._row_values(rows[case % len(rows)], single=len(names) == 1)
                        return values[names.index(name.id)] if len(values) == len(names) else None
                case _:
                    pass
        return None

    def _row_values(self, row: ast.expr, *, single: bool) -> Sequence[ast.expr]:
        match row:
            case ast.Call(func=function, args=values) if self._names.qualified(function) == "pytest.param":
                return values
            case ast.Tuple(elts=values) | ast.List(elts=values) if not single:
                return values
            case _:
                return (row,)


def _missing(test: ast.expr, *, when: bool) -> tuple[ast.expr, ...]:
    match test:
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return _missing(operand, when=not when)
        case ast.BoolOp(op=operator, values=values) if isinstance(operator, ast.Or) is when:
            return tuple(chain.from_iterable(_missing(value, when=when) for value in values))
        case ast.Call(func=ast.Attribute(value=path, attr=name), args=[], keywords=[]) if name in _CHECKS and not when:
            return (path,)
        case _:
            return ()


def _parameter_names(declared: ast.expr) -> list[str]:
    match declared:
        case ast.Constant(value=str() as text):
            return [name.strip() for name in text.split(",")]
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return [str(element.value) if isinstance(element, ast.Constant) else "" for element in elements]
        case _:
            return []
