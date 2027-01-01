from __future__ import annotations

import ast
import copy
from dataclasses import dataclass, field
import hashlib
import re
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, Final, final, override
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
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


@dataclass(frozen=True, slots=True)
class _HelperAnchors:
    tokens: tuple[str, ...]
    patterns: tuple[tuple[re.Pattern[bytes], re.Pattern[str]], ...]
    is_async: bool = False

    @property
    def empty(self) -> bool:
        return not self.tokens and not self.patterns

    def matches_unit(self, project: ProjectIndexSet, unit: SourceUnit) -> bool:
        if self.is_async:
            if not project.unit_may_match_regex(
                unit, _ASYNC_OR_STATIC_BYTES_RE, _ASYNC_OR_STATIC_RE
            ) or not project.unit_may_match_regex(unit, _ANY_ASYNC_DEF_BYTES_RE, _ANY_ASYNC_DEF_RE):
                return False
        elif not project.unit_may_match_regex(unit, _SYNC_OR_STATIC_BYTES_RE, _SYNC_OR_STATIC_RE):
            return False
        return all(project.unit_may_match_regex(unit, bpat, spat) for bpat, spat in self.patterns)


@dataclass(slots=True)
class _Index:
    project: ProjectIndexSet
    production_units: tuple[SourceUnit, ...]
    candidates: dict[tuple[str, ...], list[_Candidate]] = field(default_factory=dict)
    helpers: dict[tuple[str, ...], Mapping[bytes, tuple[_Helper, ...]]] = field(default_factory=dict)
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


_SYNC_OR_STATIC_BYTES_RE: Final = re.compile(rb"^def[ \t]+|\bstaticmethod\b", re.MULTILINE)
_SYNC_OR_STATIC_RE: Final = re.compile(r"^def[ \t]+|\bstaticmethod\b", re.MULTILINE)
_ASYNC_OR_STATIC_BYTES_RE: Final = re.compile(rb"^async[ \t]+def[ \t]+|\bstaticmethod\b", re.MULTILINE)
_ASYNC_OR_STATIC_RE: Final = re.compile(r"^async[ \t]+def[ \t]+|\bstaticmethod\b", re.MULTILINE)
_ANY_ASYNC_DEF_BYTES_RE: Final = re.compile(rb"\basync[ \t]+def[ \t]+")
_ANY_ASYNC_DEF_RE: Final = re.compile(r"\basync[ \t]+def[ \t]+")
_FSTRING_BYTES_RE: Final = re.compile(rb"\b(?:[rR]?[fF]|[fF][rR])['\"]")
_FSTRING_RE: Final = re.compile(r"\b(?:[rR]?[fF]|[fF][rR])['\"]")
_ELSE_OR_ELIF_BYTES_RE: Final = re.compile(rb"\b(?:elif|else)\b")
_ELSE_OR_ELIF_RE: Final = re.compile(r"\b(?:elif|else)\b")
_ELSE_BYTES_RE: Final = re.compile(rb"\belse\b")
_ELSE_RE: Final = re.compile(r"\belse\b")

_COMPARE_TOKENS: Final[Mapping[type[ast.cmpop], str]] = MappingProxyType(
    {
        ast.Eq: "==",
        ast.NotEq: "!=",
        ast.LtE: "<=",
        ast.GtE: ">=",
        ast.Lt: "<",
        ast.Gt: ">",
    }
)
_BINOP_TOKENS: Final[Mapping[type[ast.operator], str]] = MappingProxyType(
    {
        ast.FloorDiv: "//",
        ast.Pow: "**",
        ast.Mod: "%",
        ast.LShift: "<<",
        ast.RShift: ">>",
        ast.BitOr: "|",
        ast.BitAnd: "&",
        ast.BitXor: "^",
        ast.MatMult: "@",
    }
)
_AUGOP_TOKENS: Final[Mapping[type[ast.operator], str]] = MappingProxyType(
    {
        ast.Add: "+=",
        ast.Sub: "-=",
        ast.Mult: "*=",
        ast.Div: "/=",
        ast.FloorDiv: "//=",
        ast.Mod: "%=",
        ast.Pow: "**=",
        ast.LShift: "<<=",
        ast.RShift: ">>=",
        ast.BitOr: "|=",
        ast.BitAnd: "&=",
        ast.BitXor: "^=",
        ast.MatMult: "@=",
    }
)


@dataclass(frozen=True, slots=True)
class _AnchorNames:
    attributes: frozenset[str]
    free: frozenset[str]
    keywords: frozenset[str]
    exact_tokens: frozenset[str]
    word_tokens: frozenset[str]
    extra_patterns: tuple[tuple[re.Pattern[bytes], re.Pattern[str]], ...]


def _helper_anchors(function: _Function, shape: tuple[str, ...]) -> _HelperAnchors:
    bound = _bound_names(function)
    raw_tokens: set[str] = {kw for kind in shape if (kw := _SHAPE_KEYWORDS.get(kind)) is not None}
    is_async = isinstance(function, ast.AsyncFunctionDef)
    if is_async:
        raw_tokens.add("async")
    if function.args.posonlyargs:
        raw_tokens.add("/")
    if function.args.kwonlyargs or function.args.vararg is not None:
        raw_tokens.add("*")
    if function.args.kwarg is not None:
        raw_tokens.add("**")
    names = _collect_anchor_names(_body(function), bound)
    raw_tokens.update(names.attributes)
    raw_tokens.update(names.free)
    raw_tokens.update(names.keywords)
    raw_tokens.update(names.exact_tokens)
    raw_tokens.update(names.word_tokens)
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
        for name in sorted(names.free | names.word_tokens, key=len, reverse=True)
    )
    patterns.extend(names.extra_patterns)
    return _HelperAnchors(tuple(sorted(raw_tokens, key=len, reverse=True)), tuple(patterns), is_async=is_async)


def _bound_names(function: _Function) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(function):
        if isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return frozenset(names)


@dataclass(slots=True)
class _AnchorFlags:
    has_fstring: bool = False
    has_else: bool = False
    has_else_or_elif: bool = False


def _collect_anchor_names(body: Sequence[ast.stmt], bound: frozenset[str]) -> _AnchorNames:
    attr_names: set[str] = set()
    free_names: set[str] = set()
    keyword_names: set[str] = set()
    exact_tokens: set[str] = set()
    word_tokens: set[str] = set()
    flags = _AnchorFlags()
    for node in _walk_normalized_body(body):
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
        else:
            _record_structural_anchor(node, exact_tokens, word_tokens, flags)
    extra: list[tuple[re.Pattern[bytes], re.Pattern[str]]] = []
    if flags.has_fstring:
        extra.append((_FSTRING_BYTES_RE, _FSTRING_RE))
    if flags.has_else:
        extra.append((_ELSE_BYTES_RE, _ELSE_RE))
    elif flags.has_else_or_elif:
        extra.append((_ELSE_OR_ELIF_BYTES_RE, _ELSE_OR_ELIF_RE))
    return _AnchorNames(
        frozenset(attr_names),
        frozenset(free_names),
        frozenset(keyword_names),
        frozenset(exact_tokens),
        frozenset(word_tokens),
        tuple(extra),
    )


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


def _record_structural_anchor(
    node: ast.AST,
    exact_tokens: set[str],
    word_tokens: set[str],
    flags: _AnchorFlags,
) -> None:
    match node:
        case ast.Constant(value=None):
            word_tokens.add("None")
        case ast.Constant(value=bool() as flag):
            word_tokens.add("True" if flag else "False")
        case ast.JoinedStr():
            flags.has_fstring = True
        case ast.Is():
            word_tokens.add("is")
        case ast.IsNot():
            word_tokens.update(("is", "not"))
        case ast.In():
            word_tokens.add("in")
        case ast.NotIn():
            word_tokens.update(("not", "in"))
        case ast.And():
            word_tokens.add("and")
        case ast.Or():
            word_tokens.add("or")
        case ast.Not():
            word_tokens.add("not")
        case ast.Lambda():
            word_tokens.add("lambda")
        case ast.Assert():
            word_tokens.add("assert")
        case ast.Await():
            word_tokens.add("await")
        case ast.Break():
            word_tokens.add("break")
        case ast.Continue():
            word_tokens.add("continue")
        case ast.Global():
            word_tokens.add("global")
        case ast.Nonlocal():
            word_tokens.add("nonlocal")
        case ast.Delete():
            word_tokens.add("del")
        case ast.ExceptHandler():
            word_tokens.add("except")
        case ast.Import() | ast.ImportFrom():
            word_tokens.add("import")
        case ast.IfExp():
            word_tokens.add("if")
            flags.has_else = True
        case ast.If(orelse=orelse) if orelse:
            if len(orelse) == 1 and isinstance(orelse[0], ast.If):
                flags.has_else_or_elif = True
            else:
                flags.has_else = True
        case ast.Raise(cause=cause) if cause is not None:
            word_tokens.add("from")
        case ast.NamedExpr():
            exact_tokens.add(":=")
        case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
            word_tokens.update(("for", "in"))
        case ast.Compare(ops=ops):
            for op in ops:
                if (tok := _COMPARE_TOKENS.get(type(op))) is not None:
                    exact_tokens.add(tok)
        case ast.BinOp(op=op):
            if (tok := _BINOP_TOKENS.get(type(op))) is not None:
                exact_tokens.add(tok)
        case ast.AugAssign(op=op):
            if (tok := _AUGOP_TOKENS.get(type(op))) is not None:
                exact_tokens.add(tok)
        case ast.Subscript() | ast.List():
            exact_tokens.update(("[", "]"))
        case ast.Dict() | ast.Set():
            exact_tokens.update(("{", "}"))
        case _:
            pass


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


class _Normalizer(ast.NodeTransformer):
    def __init__(self, function: _Function) -> None:
        self._bound = {node.arg for node in walk_ast(function) if isinstance(node, ast.arg)} | {
            node.id for node in walk_ast(function) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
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


_FINGERPRINTS: WeakKeyDictionary[_Function, bytes] = WeakKeyDictionary()


def _fingerprint(function: _Function) -> bytes:
    known = _FINGERPRINTS.get(function)
    if known is None:
        known = _FINGERPRINTS[function] = hashlib.sha256(_normalized(function).encode()).digest()
    return known


def _normalized(function: _Function) -> str:
    clone = copy.deepcopy(function)
    clone.name, clone.decorator_list, clone.returns, clone.type_params = "", [], None, []
    clone.body = _body(clone)
    return ast.dump(_Normalizer(function).generic_visit(clone), annotate_fields=False)
