from __future__ import annotations

import ast
from dataclasses import dataclass, field
from functools import cached_property
import hashlib
from itertools import islice
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override
from warnings import catch_warnings, simplefilter
from weakref import WeakKeyDictionary

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import children as child_nodes, object_list, walk as walk_ast
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._short_helpers import is_substantial, short_copy


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence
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
_PRICE_LABEL = (
    '_NO_PRICE = "{no_price}"\n\n\n'
    "def {name}(cents: int, currency: str) -> str:\n"
    '    return f"{{cents // 100}}.{{cents % 100:02d}} {{currency.upper()}}" if cents else _NO_PRICE\n'
)


@dataclass(frozen=True, slots=True)
class _Helper:
    path: Path
    name: str
    line: int


@dataclass(frozen=True, slots=True)
class _Repeated:
    helper: _Helper
    severity: DiagnosticSeverity = Severity.ERROR
    advice: str = "keep one implementation and import it."


@dataclass(frozen=True, slots=True)
class _Candidate:
    path: Path
    function: _Function


@dataclass(frozen=True, slots=True)
class _ShapedFunction:
    function: _Function
    shape: tuple[str, ...]


@dataclass(frozen=True)
class _FunctionText:
    text: bytes

    def may_repeat(self, wanted: _ShapedFunction, tokens: Iterable[bytes], *, compare_bodies: bool) -> bool:
        if not all(token in self.text for token in tokens):
            return False
        if (own := self._function) is None:
            return True
        return (
            _outline(own) == _outline(wanted.function)
            and _shape(own) == wanted.shape
            and (not compare_bodies or _fingerprint(own) == _fingerprint(wanted.function))
        )

    def is_whole(self) -> bool:
        if _UNCLEAR_QUOTES.search(self.text) is not None:
            return self._function is not None
        return all(self.text.count(quotes) % 2 == 0 for quotes in _TRIPLE_QUOTES)

    @cached_property
    def _function(self) -> _Function | None:
        try:
            with catch_warnings():
                simplefilter("ignore", SyntaxWarning)
                tree = ast.parse(b"if 1:\n" + self.text if self.text[:1].isspace() else self.text)
        except SyntaxError:
            return None
        match tree.body:
            case [ast.If(body=[ast.FunctionDef() | ast.AsyncFunctionDef() as function, *_]), *_] | [
                ast.FunctionDef() | ast.AsyncFunctionDef() as function,
                *_,
            ]:
                return function
            case _:
                return None


@dataclass(frozen=True)
class _Module:
    unit: SourceUnit
    text: bytes

    @cached_property
    def functions(self) -> tuple[_FunctionText, ...]:
        starts = list(_DEFINITION_START.finditer(self.text))
        return tuple(
            self._function_at(start, islice(starts, number + 1, None))
            for number, start in enumerate(starts)
            if start["def"] and (not start["indent"] or (number and starts[number - 1]["static"]))
        )

    def may_repeat(self, wanted: _ShapedFunction, tokens: Iterable[bytes], *, compare_bodies: bool) -> bool:
        return any(function.may_repeat(wanted, tokens, compare_bodies=compare_bodies) for function in self.functions)

    def _function_at(self, start: re.Match[bytes], later: Iterable[re.Match[bytes]]) -> _FunctionText:
        begin = start.start("indent")
        for following in later:
            if len(following["indent"]) <= len(start["indent"]):
                function = _FunctionText(self.text[begin : following.start()])
                if function.is_whole():
                    return function
        return _FunctionText(self.text[begin:])


@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    production_units: tuple[SourceUnit, ...]
    candidates: dict[tuple[str, ...], list[_Candidate]] = field(default_factory=dict)
    helpers: dict[tuple[str, ...], Mapping[bytes, tuple[_Helper, ...]]] = field(default_factory=dict)
    unit_candidates: dict[Path, tuple[_ShapedFunction, ...]] = field(default_factory=dict)
    scanned_paths: set[Path] = field(default_factory=set)
    modules: tuple[_Module, ...] = ()
    complete: bool = False

    def copies(self, function: _Function, shape: tuple[str, ...], *, current_path: Path) -> tuple[_Helper, ...]:
        if self.complete:
            if shape not in self.helpers:
                self.helpers[shape] = _grouped(tuple(self.candidates.get(shape, ())))
            return self.helpers[shape].get(_fingerprint(function), ())
        self.scanned_paths.add(current_path)
        if len(self.scanned_paths) > _FULL_HELPER_SCAN_THRESHOLD:
            self._build_complete()
            return self.copies(function, shape, current_path=current_path)
        return self._scoped_copies(_ShapedFunction(function, shape))

    def _scoped_copies(self, wanted: _ShapedFunction) -> tuple[_Helper, ...]:
        self.modules = self.modules or tuple(_Module(unit, unit.prefilter_bytes()) for unit in self.production_units)
        tokens = _required_tokens(wanted)
        compare_bodies = _has_only_ascii_text(wanted.function)
        modules: Iterable[_Module] = self.modules
        for token in tokens:
            modules = [module for module in modules if token in module.text]
        matches: list[_Helper] = []
        for module in modules:
            if not module.may_repeat(wanted, tokens, compare_bodies=compare_bodies) or self.project.is_generated_unit(
                module.unit
            ):
                continue
            path = _resolved(module.unit.path)
            matches.extend(
                _Helper(path, item.function.name, item.function.lineno)
                for item in self._unit_shaped(module.unit)
                if item.shape == wanted.shape and _fingerprint(item.function) == _fingerprint(wanted.function)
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
        self.modules = ()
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
            "Only undecorated module-level functions and static methods of module-level classes are compared. Methods, nested functions and other decorated functions are skipped.",
            "Copies of three or more executable statements are errors. A shorter copy is a warning, and only when both helpers have the same name (leading underscores aside), the body has at least 16 syntax nodes and every name in it stands for the same import, builtin or module constant. One literal constant may differ, because the shared helper can take it as a parameter. A short helper that uses a function or class of its own module is not compared.",
            "Bodies are compared after renaming parameters and local names in order of first use and dropping annotations, docstrings and the function name. Constants, attribute names and called names must match exactly, so a copy that changed one literal is not reported.",
            "Both copies must be production sources in the analysed project; tests, test support, stubs and generated files are neither reported nor used as evidence. Without a project index there is no second module and nothing is reported. Every copy is reported, and there is no automatic fix.",
            "Copies in two packages of one repository are ignored when nothing links the packages: their manifests are static, reach neither each other nor a shared repository package through runtime, optional or group dependencies, and neither package imports the other. If any pyproject.toml of the repository has neither a readable [project] table nor a uv workspace table, the copies are reported.",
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
            "copied-price-label": RuleExample(
                title="Two modules carry the same one-line label",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/invoices.py": _PRICE_LABEL.format(name="_price_label", no_price="free"),
                    "app/receipts.py": _PRICE_LABEL.format(name="price_label", no_price="free"),
                },
                focus_path="app/receipts.py",
                expected_count=1,
                public=True,
                scenario="short",
            ),
            "imported-price-label": RuleExample(
                title="One module owns the label and the other imports it",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/invoices.py": _PRICE_LABEL.format(name="price_label", no_price="free"),
                    "app/receipts.py": "from app.invoices import price_label\n",
                },
                focus_path="app/receipts.py",
                expected_count=0,
                public=True,
                scenario="short",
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
            others = (
                helper
                for helper in index.copies(item.function, item.shape, current_path=here)
                if helper.path != here and not _unrelated(context, project, helper.path)
            )
            repeated = (
                next((_Repeated(other) for other in others), None)
                if len(item.shape) >= _MINIMUM_STATEMENTS
                else _short_repeat(project, here, item.function, others)
            )
            if repeated is None or context.suppressions.is_suppressed(item.function.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=item.function.lineno,
                    col=item.function.col_offset + 1,
                    code=self.code,
                    severity=repeated.severity,
                    message=(
                        f"`{item.function.name}` repeats `{repeated.helper.name}` at "
                        f"{repeated.helper.path.name}:{repeated.helper.line}; {repeated.advice}"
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


_DEFINITION_START: Final = re.compile(
    rb"^(?:\xef\xbb\xbf|\f)*(?P<indent>[ \t]*)"
    rb"(?:(?P<def>(?:async[ \t]+)?def\b)|class\b|(?P<static>@[ \t(]*staticmethod\b)|@)",
    re.MULTILINE,
)
_UNCLEAR_QUOTES: Final = re.compile(rb"""'\"{3}|"'{3}|\\\r?\n|#[^\n]*(?:\"{3}|'{3})""")
_TRIPLE_QUOTES: Final = (b'"""', b"'''")


def _required_tokens(wanted: _ShapedFunction) -> tuple[bytes, ...]:
    bound = _bound_names(wanted.function)
    words = {"def", *(keyword for kind in wanted.shape if (keyword := _SHAPE_KEYWORDS.get(kind)) is not None)}
    if len(wanted.shape) < _MINIMUM_STATEMENTS:
        words.add(wanted.function.name.lstrip("_"))
    for node in _walk_normalized_body(_body(wanted.function)):
        match node:
            case ast.Attribute(attr=word) | ast.keyword(arg=str() as word):
                words.add(word)
            case ast.Name(id=word) if word not in bound and _NORMALIZED_NAME.match(word) is None:
                words.add(word)
            case ast.Constant(value=None | bool() as value):
                words.add(str(value))
            case _:
                pass
    return tuple(word.encode("ascii") for word in sorted(words, key=len, reverse=True) if word.isascii())


def _has_only_ascii_text(function: _Function) -> bool:
    return all(
        not isinstance(node, ast.Constant) or not isinstance(node.value, str) or node.value.isascii()
        for node in walk_ast(function)
    )


def _bound_names(function: _Function) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(function):
        if isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return frozenset(names)


def _walk_normalized_body(body: Sequence[ast.stmt]) -> Iterator[ast.AST]:
    stack: list[ast.AST] = list(reversed(body))
    while stack:
        node = stack.pop()
        if isinstance(node, ast.AnnAssign):
            if node.value is not None:
                stack.extend((node.value, node.target))
            continue
        yield node
        if isinstance(node, ast.arg):
            continue
        stack.extend(child_nodes(node))


def _short_repeat(
    project: ProjectIndexSet, here: Path, function: _Function, others: Iterable[_Helper]
) -> _Repeated | None:
    if (unit := project.unit(here)) is None:
        return None
    names = _free_names(function)
    for other in others:
        if (
            other.name.lstrip("_") != function.name.lstrip("_")
            or (other_unit := project.unit(other.path)) is None
            or (found := short_copy(names, unit, other_unit)) is None
        ):
            continue
        advice = (
            "keep one implementation and import it."
            if found.differing_constant is None
            else f"keep one implementation that takes `{found.differing_constant}` as a parameter."
        )
        return _Repeated(other, Severity.WARNING, advice)
    return None


def _free_names(function: _Function) -> frozenset[str]:
    bound = _bound_names(function)
    defaults = (*function.args.defaults, *(default for default in function.args.kw_defaults if default is not None))
    nodes = (*_walk_normalized_body(_body(function)), *(node for default in defaults for node in walk_ast(default)))
    return frozenset(node.id for node in nodes if isinstance(node, ast.Name) and node.id not in bound)


def _unrelated(context: PythonFileContext, project: ProjectIndexSet, other: Path) -> bool:
    session = context.session
    return session.nominal_project.proves_unlinked(_resolved(context.path), other, session.first_party, project)


def _grouped(candidates: tuple[_Candidate, ...]) -> Mapping[bytes, tuple[_Helper, ...]]:
    grouped: dict[bytes, list[_Helper]] = {}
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
                if _is_long_enough(node, shape):
                    yield _ShapedFunction(node, shape)
            case ast.ClassDef(body=body):
                for member in body:
                    if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and _static(member):
                        shape = _shape(member)
                        if _is_long_enough(member, shape):
                            yield _ShapedFunction(member, shape)
            case _:
                pass


def _is_long_enough(function: _Function, shape: tuple[str, ...]) -> bool:
    return len(shape) >= _MINIMUM_STATEMENTS or is_substantial(_body(function))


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


def _outline(function: _Function) -> tuple[int, ...]:
    arguments = function.args
    return tuple(len(part) for part in (_body(function), arguments.posonlyargs, arguments.args, arguments.kwonlyargs))


_FINGERPRINTS: WeakKeyDictionary[_Function, bytes] = WeakKeyDictionary()


def _fingerprint(function: _Function) -> bytes:
    known = _FINGERPRINTS.get(function)
    if known is None:
        known = _FINGERPRINTS[function] = hashlib.sha256(_normalized(function).encode()).digest()
    return known


def _normalized(function: _Function) -> str:
    return _Normalizer(_bound_names(function)).text([type(function).__name__, function.args, _body(function)])


@final
class _Normalizer:
    def __init__(self, bound: frozenset[str]) -> None:
        self._bound = bound
        self._names: dict[str, str] = {}

    def text(self, value: object) -> str:
        match value:
            case ast.Name(id=name) | ast.arg(arg=name):
                return self._names.setdefault(name, f"_{len(self._names)}") if name in self._bound else name
            case ast.AnnAssign(value=None):
                return "Pass([])"
            case ast.AnnAssign(target=target, value=assigned):
                return f"Assign({self.text([[target], assigned, None])})"
            case ast.AST():
                fields: dict[str, object] = dict(ast.iter_fields(value))
                return f"{type(value).__name__}({self.text(list(fields.values()))})"
            case _:
                return f"[{','.join(map(self.text, value))}]" if object_list(value) else repr(value)
