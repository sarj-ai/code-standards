from __future__ import annotations

import ast
from collections.abc import Mapping
import copy
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MINIMUM_STATEMENTS = 3
_HELPER = (
    "def {name}(value: str) -> str:\n"
    "    try:\n"
    "        ZoneInfo(value)\n"
    "    except ZoneInfoNotFoundError:\n"
    "        raise ValueError(value) from None\n"
    "    return value\n"
)
_IMPORTS = "from zoneinfo import ZoneInfo, ZoneInfoNotFoundError\n\n\n"


@dataclass(frozen=True, slots=True)
class _Helper:
    path: Path
    name: str
    line: int


@dataclass(frozen=True, slots=True)
class _Index:
    project: ProjectIndexSet
    helpers: Mapping[str, tuple[_Helper, ...]]


@final
class DuplicateModuleHelper(ProjectRule):
    id = "duplicate-module-helper"
    code = "SARJ760"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="A module-level helper repeats another production module's helper body.",
        rationale=(
            "Two modules carrying the same helper body are two implementations of one behaviour: "
            "a fix or edge case applied to one copy silently misses the other."
        ),
        remediation=(
            "Keep one implementation in the module that owns the concept and import it from the other, "
            "or replace both with the standard-library or installed-library call they reimplement."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only undecorated module-level functions and static methods of module-level classes with at least three executable statements are compared. Methods, nested functions and other decorated functions are skipped.",
            "Bodies are compared after renaming parameters and local names in order of first use and dropping annotations, docstrings and the function name. Constants, attribute names and called names must match exactly, so a copy that changed one literal is not reported.",
            "Both copies must be production sources in the analysed project; tests, test support, stubs and generated files are neither reported nor used as evidence. Without a project index there is no second module and nothing is reported. Every copy is reported, and there is no automatic fix.",
        ),
        examples=(
            RuleExample(
                example_id="copied-timezone-check",
                title="Two modules carry the same timezone check",
                outcome=ExampleOutcome.MATCH,
                files=(
                    ExampleFile.python("app/schedules.py", _IMPORTS + _HELPER.format(name="validate_tz")),
                    ExampleFile.python("app/windows.py", _IMPORTS + _HELPER.format(name="_validate_timezone")),
                ),
                focus_path=PurePosixPath("app/windows.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="imported-timezone-check",
                title="One module owns the check and the other imports it",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    ExampleFile.python("app/schedules.py", _IMPORTS + _HELPER.format(name="validate_tz")),
                    ExampleFile.python("app/windows.py", "from app.schedules import validate_tz\n"),
                ),
                focus_path=PurePosixPath("app/windows.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._index: _Index | None = None

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._index = None

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = context.session.project
        if project is None or context.tree is None or not _production(context.path, context.source):
            return []
        index = self._helpers(project)
        here = _resolved(context.path)
        findings: list[Diagnostic] = []
        for function in _candidates(context.tree):
            other = next((helper for helper in index.get(_fingerprint(function), ()) if helper.path != here), None)
            if other is None or context.suppressions.is_suppressed(function.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=function.lineno,
                    col=function.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{function.name}` repeats `{other.name}` at {other.path.name}:{other.line}; "
                        "keep one implementation and import it."
                    ),
                )
            )
        return findings

    def _helpers(self, project: ProjectIndexSet) -> Mapping[str, tuple[_Helper, ...]]:
        if self._index is not None and self._index.project is project:
            return self._index.helpers
        grouped: dict[str, list[_Helper]] = {}
        for unit in project.source_units:
            if unit.tree is None or not _production(unit.path, unit.source):
                continue
            path = _resolved(unit.path)
            for function in _candidates(unit.tree):
                grouped.setdefault(_fingerprint(function), []).append(_Helper(path, function.name, function.lineno))
        index = {
            key: tuple(sorted(copies, key=lambda helper: (str(helper.path), helper.line)))
            for key, copies in grouped.items()
            if len({helper.path for helper in copies}) > 1
        }
        self._index = _Index(project, index)
        return index


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _candidates(tree: ast.Module) -> Iterator[_Function]:
    for node in tree.body:
        match node:
            case ast.FunctionDef(decorator_list=[]) | ast.AsyncFunctionDef(decorator_list=[]):
                if _statements(node) >= _MINIMUM_STATEMENTS:
                    yield node
            case ast.ClassDef(body=body):
                yield from (
                    member
                    for member in body
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
                    and _static(member)
                    and _statements(member) >= _MINIMUM_STATEMENTS
                )
            case _:
                pass


def _static(function: _Function) -> bool:
    match function.decorator_list:
        case [ast.Name(id="staticmethod")]:
            return True
        case _:
            return False


def _body(function: _Function) -> list[ast.stmt]:
    match function.body:
        case [ast.Expr(value=ast.Constant(value=str())), *rest]:
            return rest
        case body:
            return body


def _statements(function: _Function) -> int:
    return sum(isinstance(node, ast.stmt) for statement in _body(function) for node in ast.walk(statement))


class _Normalizer(ast.NodeTransformer):
    def __init__(self, function: _Function) -> None:
        self._bound = {node.arg for node in ast.walk(function) if isinstance(node, ast.arg)} | {
            node.id for node in ast.walk(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        }
        self._names: dict[str, str] = {}

    def _rename(self, name: str) -> str:
        if name not in self._bound:
            return name
        return self._names.setdefault(name, f"_{len(self._names)}")

    @override
    def visit_Name(self, node: ast.Name) -> ast.AST:
        return ast.Name(id=self._rename(node.id))

    @override
    def visit_arg(self, node: ast.arg) -> ast.AST:
        return ast.arg(arg=self._rename(node.arg))

    @override
    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is None:
            return ast.Pass()
        return self.generic_visit(ast.Assign(targets=[node.target], value=node.value))


def _fingerprint(function: _Function) -> str:
    clone = copy.deepcopy(function)
    clone.name, clone.decorator_list, clone.returns, clone.type_params = "", [], None, []
    clone.body = _body(clone)
    return ast.dump(_Normalizer(function).generic_visit(clone), annotate_fields=False)
