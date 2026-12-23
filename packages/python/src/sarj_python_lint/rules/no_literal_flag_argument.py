from __future__ import annotations

import ast
from dataclasses import dataclass
import re
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_STORE = (
    "class PromptChangeCheck:\n"
    "    async def lock_and_check(self, scenario_id: str, *, reject_new_duplicates: bool = False) -> bool:\n"
    "        try:\n"
    "            return await self._changed(scenario_id)\n"
    "        except DuplicateLanguageError:\n"
    "            if reject_new_duplicates:\n"
    "                raise\n"
    "            return True\n"
)
_SPLIT_STORE = (
    "class PromptChangeCheck:\n"
    "    async def lock_and_check(self, scenario_id: str) -> bool:\n"
    "        try:\n"
    "            return await self._changed(scenario_id)\n"
    "        except DuplicateLanguageError:\n"
    "            return True\n\n"
    "    async def lock_and_check_strict(self, scenario_id: str) -> bool:\n"
    "        return await self._changed(scenario_id)\n"
)
_CALLER = (
    "from app.store import PromptChangeCheck\n\n\n"
    "async def save(check: PromptChangeCheck, scenario_id: str) -> bool:\n"
    "    return await check.lock_and_check(scenario_id, reject_new_duplicates={value})\n"
)


@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    literal: dict[str, dict[str, bool]]
    complete: bool


_FULL_SCAN_THRESHOLD = 32


@final
class NoLiteralFlagArgument(ProjectRule):
    id = "no-literal-flag-argument"
    code = "SARJ770"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Split a function whose keyword-only bool flag every caller passes as a literal.",
        rationale=(
            "When every caller writes `flag=True` or `flag=False`, each call site already knows which branch it "
            "wants, so the function is two operations behind one name. Readers must trace the flag into the body "
            "to learn what a call does, and the branches share parameters and tests they do not need."
        ),
        remediation=(
            "Split the function into two named functions, one per branch, sharing a private helper for the common "
            "part; or, when there are more than two behaviours, pass a StrEnum mode and match on it."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks keyword-only parameters annotated `bool` that an `if`, `while` or conditional-expression "
                "test reads directly, negated, or as an operand of `and`/`or`. Ruff's FBT001 and FBT002 already "
                "cover positional bool parameters."
            ),
            (
                "Reports only when at least one production call passes the keyword and every production call that "
                "passes it uses `True` or `False`. Calls are matched by callee name and keyword, not by resolving "
                "the callee, so another function with the same name and keyword that receives a computed value "
                "suppresses the finding. Calls that omit the keyword and test calls are ignored."
            ),
            (
                "A flag forwarded unchanged to another function counts as a computed value there. Without a "
                "project index only the checked file's calls are used. There is no automatic fix."
            ),
        ),
        examples={
            "literal-flag-callers": RuleExample(
                title="Every caller passes the flag as a literal",
                outcome=ExampleOutcome.MATCH,
                files={"app/store.py": _STORE, "app/save.py": _CALLER.format(value="True")},
                focus_path="app/store.py",
                expected_count=1,
                public=True,
            ),
            "split-operations": RuleExample(
                title="Each behaviour has its own name",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/store.py": _SPLIT_STORE},
                focus_path="app/store.py",
                expected_count=0,
                public=True,
            ),
            "computed-flag": RuleExample(
                title="A caller passes a computed fact",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/store.py": _STORE, "app/save.py": _CALLER.format(value="scenario_id.startswith('v')")},
                focus_path="app/store.py",
                expected_count=0,
                public=False,
            ),
        },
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
        if context.tree is None or not _production(context.path, context.source) or "bool" not in context.source:
            return []
        flagged = [
            (function, parameters)
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if not function.name.startswith("test_") and (parameters := list(_tested_flags(function)))
        ]
        if not flagged:
            return []
        names = frozenset(function.name for function, _ in flagged)
        literal = self._literal_calls(context.tree, names)
        findings: list[Diagnostic] = []
        for function, parameters in flagged:
            for parameter in parameters:
                if not literal.get(function.name, {}).get(parameter.arg) or context.suppressions.is_suppressed(
                    parameter.lineno, self.code
                ):
                    continue
                findings.append(
                    Diagnostic(
                        path=context.path,
                        line=parameter.lineno,
                        col=parameter.col_offset + 1,
                        code=self.code,
                        severity=Severity.ERROR,
                        message=(
                            f"Every call passes `{parameter.arg}=` to `{function.name}` as a literal, so the caller "
                            "already chooses the branch; split it into two named functions or pass a StrEnum mode."
                        ),
                    )
                )
        return findings

    def _literal_calls(self, tree: ast.Module, names: frozenset[str]) -> Mapping[str, Mapping[str, bool]]:
        project = self.project_indexes
        if project is None:
            return _literal_keywords([tree], names=names)
        if self._index is None or self._index.project is not project:
            self._index = _Index(project, {}, complete=False)
        index = self._index
        if index.complete:
            return index.literal
        missing = names - index.literal.keys()
        if not missing:
            return index.literal
        if len(index.literal) + len(missing) > _FULL_SCAN_THRESHOLD or not all(name.isascii() for name in missing):
            trees = (
                unit_tree
                for unit in project.source_units
                if unit.path.suffix != ".pyi"
                and not is_test_path(unit.path)
                and not is_test_support_path(unit.path)
                and "=" in unit.source
                and not project.is_generated_unit(unit)
                and (unit_tree := unit.tree) is not None
            )
            index.literal = _literal_keywords(trees)
            index.complete = True
            return index.literal
        missing_tuple = tuple(sorted(missing))
        pattern = re.compile(rf"\b(?:{'|'.join(re.escape(name) for name in missing_tuple)})\s*\(")
        trees = (
            unit_tree
            for unit in project.source_units
            if unit.path.suffix != ".pyi"
            and not is_test_path(unit.path)
            and not is_test_support_path(unit.path)
            and project.unit_may_contain_all(unit, ("=",))
            and project.unit_may_contain_any(unit, missing_tuple)
            and pattern.search(unit.prefilter_text) is not None
            and not project.is_generated_unit(unit)
            and (unit_tree := unit.tree) is not None
        )
        found = _literal_keywords(trees, names=missing)
        for name in missing:
            index.literal[name] = found.get(name, {})
        return index.literal


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _literal_keywords(
    trees: Iterable[ast.Module], *, names: frozenset[str] | None = None
) -> dict[str, dict[str, bool]]:
    literal: dict[str, dict[str, bool]] = {}
    for tree in trees:
        for node in walk_ast(tree):
            _record_call_keywords(node, literal, names)
    return literal


def _record_call_keywords(node: ast.AST, literal: dict[str, dict[str, bool]], names: frozenset[str] | None) -> None:
    match node:
        case ast.Call(func=ast.Attribute(attr=name) | ast.Name(id=name), keywords=keywords) if keywords and (
            names is None or name in names
        ):
            passed = literal.setdefault(name, {})
            for keyword in keywords:
                if keyword.arg is not None:
                    passed[keyword.arg] = passed.get(keyword.arg, True) and _is_bool_literal(keyword.value)
        case _:
            pass


def _is_bool_literal(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=bool()):
            return True
        case _:
            return False


def _tested_flags(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.arg]:
    flags = {
        parameter.arg: parameter for parameter in function.args.kwonlyargs if _is_bool_annotation(parameter.annotation)
    }
    if not flags:
        return
    tested = {
        name
        for node in walk_ast(function)
        if isinstance(node, ast.If | ast.IfExp | ast.While)
        for name in _test_names(node.test)
    }
    yield from (parameter for name, parameter in flags.items() if name in tested)


def _is_bool_annotation(annotation: ast.expr | None) -> bool:
    current = annotation
    while (
        isinstance(current, ast.Subscript)
        and terminal_name(current.value) == "Annotated"
        and isinstance(current.slice, ast.Tuple)
        and current.slice.elts
    ):
        current = current.slice.elts[0]
    return current is not None and terminal_name(current) == "bool"


def _test_names(test: ast.expr) -> Iterator[str]:
    match test:
        case ast.Name(id=name) | ast.UnaryOp(op=ast.Not(), operand=ast.Name(id=name)):
            yield name
        case (
            ast.Compare(
                left=ast.Name(id=name),
                ops=[ast.Is() | ast.IsNot() | ast.Eq() | ast.NotEq()],
                comparators=[ast.Constant(value=bool())],
            )
            | ast.Compare(
                left=ast.Constant(value=bool()),
                ops=[ast.Is() | ast.IsNot() | ast.Eq() | ast.NotEq()],
                comparators=[ast.Name(id=name)],
            )
        ):
            yield name
        case ast.BoolOp(values=values):
            for value in values:
                yield from _test_names(value)
        case _:
            pass
