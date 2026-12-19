from __future__ import annotations

import ast
import copy
from dataclasses import dataclass, field
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_MINIMUM_STATEMENTS = 3
_FULL_HELPER_SCAN_THRESHOLD = 32
_NORMALIZED_NAME = re.compile(r"^_\d+$")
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
class _Candidate:
    path: Path
    function: _Function


@dataclass(frozen=True, slots=True)
class _ShapedFunction:
    function: _Function
    shape: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _HelperAnchors:
    tokens: tuple[str, ...]
    patterns: tuple[tuple[re.Pattern[bytes], re.Pattern[str]], ...]

    @property
    def empty(self) -> bool:
        return not self.tokens and not self.patterns

    def matches_unit(self, project: ProjectIndexSet, unit: SourceUnit) -> bool:
        return all(project.unit_may_match_regex(unit, bpat, spat) for bpat, spat in self.patterns)


@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    production_units: tuple[SourceUnit, ...]
    candidates: dict[tuple[str, ...], list[_Candidate]] = field(default_factory=dict)
    helpers: dict[tuple[str, ...], Mapping[str, tuple[_Helper, ...]]] = field(default_factory=dict)
    unit_candidates: dict[Path, tuple[_ShapedFunction, ...]] = field(default_factory=dict)
    scanned_paths: set[Path] = field(default_factory=set)
    complete: bool = False

    def copies(self, function: _Function, shape: tuple[str, ...], *, current_path: Path) -> tuple[_Helper, ...]:
        if self.complete:
            if shape not in self.helpers:
                self.helpers[shape] = _grouped(tuple(self.candidates.get(shape, ())))
            return self.helpers[shape].get(_fingerprint(function), ())
        self.scanned_paths.add(current_path)
        anchors = _helper_anchors(function, shape)
        if anchors.empty or len(self.scanned_paths) > _FULL_HELPER_SCAN_THRESHOLD:
            self._build_complete()
            return self.copies(function, shape, current_path=current_path)
        return self._scoped_copies(function, shape, anchors)

    def _scoped_copies(
        self, function: _Function, shape: tuple[str, ...], anchors: _HelperAnchors
    ) -> tuple[_Helper, ...]:
        fingerprint = _fingerprint(function)
        matches: list[_Helper] = []
        raw_tokens = (*anchors.tokens, "def")
        for unit in self.production_units:
            if (
                not self.project.unit_may_contain_all(unit, raw_tokens)
                or not anchors.matches_unit(self.project, unit)
                or self.project.is_generated_unit(unit)
            ):
                continue
            shaped = self._unit_shaped(unit)
            if not shaped:
                continue
            path = _resolved(unit.path)
            matches.extend(
                _Helper(path, item.function.name, item.function.lineno)
                for item in shaped
                if item.shape == shape and _fingerprint(item.function) == fingerprint
            )
        if len({helper.path for helper in matches}) <= 1:
            return ()
        return tuple(sorted(matches, key=lambda helper: (str(helper.path), helper.line)))

    def _unit_shaped(self, unit: SourceUnit) -> tuple[_ShapedFunction, ...]:
        if (cached := self.unit_candidates.get(unit.path)) is not None:
            return cached
        shaped = () if unit.tree is None else tuple(_candidates(unit.tree))
        self.unit_candidates[unit.path] = shaped
        return shaped

    def _build_complete(self) -> None:
        if self.complete:
            return
        shaped_map: dict[tuple[str, ...], list[_Candidate]] = {}
        for unit in self.production_units:
            if not self.project.unit_may_contain_all(unit, ("def",)) or self.project.is_generated_unit(unit):
                continue
            shaped = self._unit_shaped(unit)
            if not shaped:
                continue
            path = _resolved(unit.path)
            for item in shaped:
                shaped_map.setdefault(item.shape, []).append(_Candidate(path, item.function))
        self.candidates = shaped_map
        self.helpers.clear()
        self.complete = True


@final
class DuplicateModuleHelper(ProjectRule):
    id = "duplicate-module-helper"
    code = "SARJ760"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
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
        examples={
            "copied-timezone-check": RuleExample(
                title="Two modules carry the same timezone check",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/schedules.py": _IMPORTS + _HELPER.format(name="validate_tz"),
                    "app/windows.py": _IMPORTS + _HELPER.format(name="_validate_timezone"),
                },
                focus_path="app/windows.py",
                expected_count=1,
                public=True,
            ),
            "imported-timezone-check": RuleExample(
                title="One module owns the check and the other imports it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/schedules.py": _IMPORTS + _HELPER.format(name="validate_tz"),
                    "app/windows.py": "from app.schedules import validate_tz\n",
                },
                focus_path="app/windows.py",
                expected_count=0,
                public=True,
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
        project = context.session.project
        if project is None or context.tree is None or not _production(context.path, context.source):
            return []
        local = list(_candidates(context.tree))
        if not local:
            return []
        index = self._helpers(project)
        here = _resolved(context.path)
        findings: list[Diagnostic] = []
        for item in local:
            other = next(
                (
                    helper
                    for helper in index.copies(item.function, item.shape, current_path=here)
                    if helper.path != here
                ),
                None,
            )
            if other is None or context.suppressions.is_suppressed(item.function.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=item.function.lineno,
                    col=item.function.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message=(
                        f"`{item.function.name}` repeats `{other.name}` at {other.path.name}:{other.line}; "
                        "keep one implementation and import it."
                    ),
                )
            )
        return findings

    def _helpers(self, project: ProjectIndexSet) -> _Index:
        if self._index is not None and self._index.project is project:
            return self._index
        production_units = tuple(
            unit
            for unit in project.source_units
            if unit.path.suffix != ".pyi" and not is_test_path(unit.path) and not is_test_support_path(unit.path)
        )
        self._index = _Index(project, production_units)
        return self._index


_SHAPE_KEYWORDS: Final = MappingProxyType(
    {
        "Try": "try",
        "TryStar": "try",
        "Raise": "raise",
        "While": "while",
        "With": "with",
        "AsyncWith": "async",
        "AsyncFor": "async",
        "Match": "match",
        "Yield": "yield",
        "YieldFrom": "yield",
        "Return": "return",
        "For": "for",
        "If": "if",
    }
)


@dataclass(frozen=True, slots=True)
class _AnchorNames:
    attributes: frozenset[str]
    free: frozenset[str]
    keywords: frozenset[str]


def _helper_anchors(function: _Function, shape: tuple[str, ...]) -> _HelperAnchors:
    bound = _bound_names(function)
    raw_tokens: set[str] = {kw for kind in shape if (kw := _SHAPE_KEYWORDS.get(kind)) is not None}
    if isinstance(function, ast.AsyncFunctionDef):
        raw_tokens.add("async")
    names = _collect_anchor_names(_body(function), bound)
    raw_tokens.update(names.attributes)
    raw_tokens.update(names.free)
    raw_tokens.update(names.keywords)
    patterns: list[tuple[re.Pattern[bytes], re.Pattern[str]]] = [
        (re.compile(rf"\.\s*{re.escape(attr)}\b".encode("ascii")), re.compile(rf"\.\s*{re.escape(attr)}\b"))
        for attr in sorted(names.attributes, key=len, reverse=True)
    ]
    patterns.extend(
        (re.compile(rf"\b{re.escape(kw)}\s*=".encode("ascii")), re.compile(rf"\b{re.escape(kw)}\s*="))
        for kw in sorted(names.keywords, key=len, reverse=True)
    )
    patterns.extend(
        (re.compile(rf"\b{re.escape(name)}\b".encode("ascii")), re.compile(rf"\b{re.escape(name)}\b"))
        for name in sorted(names.free, key=len, reverse=True)
    )
    return _HelperAnchors(tuple(sorted(raw_tokens, key=len, reverse=True)), tuple(patterns))


def _bound_names(function: _Function) -> frozenset[str]:
    names: set[str] = set()
    for node in ast.walk(function):
        if isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return frozenset(names)


def _collect_anchor_names(body: Sequence[ast.stmt], bound: frozenset[str]) -> _AnchorNames:
    attr_names: set[str] = set()
    free_names: set[str] = set()
    keyword_names: set[str] = set()
    for statement in body:
        for node in ast.walk(statement):
            if isinstance(node, ast.Attribute) and node.attr.isascii():
                attr_names.add(node.attr)
            elif isinstance(node, ast.keyword) and node.arg is not None and node.arg.isascii():
                keyword_names.add(node.arg)
            elif (
                isinstance(node, ast.Name)
                and node.id not in bound
                and node.id.isascii()
                and _NORMALIZED_NAME.match(node.id) is None
            ):
                free_names.add(node.id)
    return _AnchorNames(frozenset(attr_names), frozenset(free_names), frozenset(keyword_names))


def _grouped(candidates: tuple[_Candidate, ...]) -> Mapping[str, tuple[_Helper, ...]]:
    grouped: dict[str, list[_Helper]] = {}
    for candidate in candidates:
        function = candidate.function
        grouped.setdefault(_fingerprint(function), []).append(_Helper(candidate.path, function.name, function.lineno))
    return {
        key: tuple(sorted(copies, key=lambda helper: (str(helper.path), helper.line)))
        for key, copies in grouped.items()
        if len({helper.path for helper in copies}) > 1
    }


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


def _resolved(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _candidates(tree: ast.Module) -> Iterator[_ShapedFunction]:
    for node in tree.body:
        match node:
            case ast.FunctionDef(decorator_list=[]) | ast.AsyncFunctionDef(decorator_list=[]):
                shape = _shape(node)
                if len(shape) >= _MINIMUM_STATEMENTS:
                    yield _ShapedFunction(node, shape)
            case ast.ClassDef(body=body):
                for member in body:
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and _static(member):
                        shape = _shape(member)
                        if len(shape) >= _MINIMUM_STATEMENTS:
                            yield _ShapedFunction(member, shape)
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


def _shape(function: _Function) -> tuple[str, ...]:
    kinds: list[str] = []
    for root in _body(function):
        queue: list[ast.AST] = [root]
        index = 0
        while index < len(queue):
            node = queue[index]
            index += 1
            match node:
                case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
                    kinds.append(type(node).__name__)
                    queue.extend(node.body)
                    queue.extend(node.orelse)
                case ast.Try() | ast.TryStar():
                    kinds.append(type(node).__name__)
                    queue.extend(node.body)
                    queue.extend(node.handlers)
                    queue.extend(node.orelse)
                    queue.extend(node.finalbody)
                case ast.Match():
                    kinds.append("Match")
                    queue.extend(node.cases)
                case ast.With() | ast.AsyncWith() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                    kinds.append(type(node).__name__)
                    queue.extend(node.body)
                case ast.ExceptHandler() | ast.match_case():
                    queue.extend(node.body)
                case ast.AnnAssign():
                    kinds.append("Pass" if node.value is None else "Assign")
                case ast.stmt():
                    kinds.append(type(node).__name__)
                case _:
                    pass
    return tuple(kinds)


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
