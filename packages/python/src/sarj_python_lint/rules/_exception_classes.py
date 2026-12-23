from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name as reference_name
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


def _builtin_exception_names() -> frozenset[str]:
    names: set[str] = set()
    pending: list[type[BaseException]] = [BaseException]
    while pending:
        current = pending.pop()
        if current.__module__ == "builtins" and current.__name__ not in names:
            names.add(current.__name__)
            pending.extend(current.__subclasses__())
    return frozenset(names)


_BUILTIN_EXCEPTIONS = _builtin_exception_names()
_MAX_DEPTH = 16
_HANDLER_REGISTRATIONS = frozenset({"exception_handler", "add_exception_handler"})
_FULL_CLASS_SCAN_THRESHOLD = 64
_FULL_REF_SCAN_THRESHOLD = 64


@dataclass(frozen=True, slots=True)
class ExceptionClass:
    path: Path
    node: ast.ClassDef
    bases: tuple[str, ...]


@dataclass(slots=True)
class _References:
    named: set[str] = field(default_factory=set)
    framework_mapped: set[str] = field(default_factory=set)
    guard_raised: set[str] = field(default_factory=set)
    raised_in_validator: set[str] = field(default_factory=set)


@dataclass(slots=True)
class ExceptionClassFacts:
    _classes: dict[str, list[ExceptionClass]] = field(default_factory=dict)
    _subclassed: set[str] = field(default_factory=set)
    _units: tuple[SourceUnit, ...] = ()
    _class_units: tuple[SourceUnit, ...] = ()
    _project: ProjectIndexSet | None = None
    _single_trees: tuple[tuple[str, ast.Module], ...] = ()
    _all_classes_loaded: bool = False
    _loaded_class_defs: set[str] = field(default_factory=set)
    _loaded_subclasses: set[str] = field(default_factory=set)
    _scanned_class_paths: set[Path] = field(default_factory=set)
    references: _References | None = None
    _partial_refs: _References = field(default_factory=_References)
    _partial_ref_names: set[str] = field(default_factory=set)

    @property
    def classes(self) -> dict[str, list[ExceptionClass]]:
        self._load_all_classes()
        return self._classes

    @property
    def subclassed(self) -> set[str]:
        self._load_all_classes()
        return self._subclassed

    @property
    def named(self) -> set[str]:
        return self._references().named

    @property
    def framework_mapped(self) -> set[str]:
        return self._references().framework_mapped

    @property
    def guard_raised(self) -> set[str]:
        return self._references().guard_raised

    @property
    def raised_in_validator(self) -> set[str]:
        return self._references().raised_in_validator

    def class_definitions(self, name: str) -> tuple[ExceptionClass, ...]:
        self._ensure_class_def(name)
        return tuple(self._classes.get(name, ()))

    def is_subclassed(self, name: str) -> bool:
        self._ensure_subclassed(name)
        return name in self._subclassed

    def is_named(self, name: str) -> bool:
        return name in self._references_for((name,)).named

    def is_framework_mapped(self, name: str) -> bool:
        return name in self._references_for((name,)).framework_mapped

    def is_guard_raised(self, name: str) -> bool:
        return name in self._references_for((name,)).guard_raised

    def is_raised_in_validator(self, name: str) -> bool:
        return name in self._references_for((name,)).raised_in_validator

    def _ensure_class_def(self, name: str) -> None:
        if self._all_classes_loaded or name in self._loaded_class_defs:
            return
        if len(self._loaded_class_defs) >= _FULL_CLASS_SCAN_THRESHOLD:
            self._load_all_classes()
            return
        pattern = re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b", re.MULTILINE) if name.isascii() else None
        bytes_pattern = (
            re.compile(rf"^[ \t]*class[ \t]+{re.escape(name)}\b".encode("ascii"), re.MULTILINE)
            if name.isascii()
            else None
        )
        for unit in self._class_units:
            self._maybe_scan_class_unit(unit, name, pattern, bytes_pattern)
        self._loaded_class_defs.add(name)

    def _ensure_subclassed(self, name: str) -> None:
        if self._all_classes_loaded or name in self._loaded_subclasses:
            return
        if len(self._loaded_subclasses) >= _FULL_CLASS_SCAN_THRESHOLD:
            self._load_all_classes()
            return
        pattern = re.compile(rf"\b{re.escape(name)}\b") if name.isascii() else None
        for unit in self._class_units:
            self._maybe_scan_class_unit(unit, name, pattern, None)
        self._loaded_subclasses.add(name)
        self._loaded_class_defs.add(name)

    def _maybe_scan_class_unit(
        self,
        unit: SourceUnit,
        name: str,
        pattern: re.Pattern[str] | None,
        bytes_pattern: re.Pattern[bytes] | None,
    ) -> None:
        if unit.path in self._scanned_class_paths:
            return
        if self._project is not None:
            if not self._project.unit_may_contain_all(unit, ("class", name)):
                return
            if (
                bytes_pattern is not None
                and pattern is not None
                and not self._project.unit_may_match_regex(unit, bytes_pattern, pattern)
            ):
                return
            if self._project.is_generated_unit(unit):
                self._scanned_class_paths.add(unit.path)
                return
        text = unit.prefilter_text
        if name not in text or (pattern is not None and pattern.search(text) is None):
            return
        self._scanned_class_paths.add(unit.path)
        if (tree := unit.tree) is not None:
            _collect_classes(self._classes, self._subclassed, unit.path, tree)

    def _load_all_classes(self) -> None:
        if self._all_classes_loaded:
            return
        for unit in self._class_units:
            if unit.path in self._scanned_class_paths:
                continue
            self._scanned_class_paths.add(unit.path)
            if self._project is not None and (
                not self._project.unit_may_contain_all(unit, ("class",)) or self._project.is_generated_unit(unit)
            ):
                continue
            if (tree := unit.tree) is not None:
                _collect_classes(self._classes, self._subclassed, unit.path, tree)
        self._all_classes_loaded = True

    def _scan_references(self, target: _References, tracked: frozenset[str]) -> None:
        pattern = _tracked_pattern(tracked)
        if self._single_trees:
            for source, tree in self._single_trees:
                if pattern is None or not source.isascii() or pattern.search(source) is not None:
                    _collect_references(target, tree, tracked)
            return
        tracked_tokens = tuple(tracked)
        for unit in self._units:
            if self._project is not None:
                if not self._project.unit_may_contain_any(unit, tracked_tokens):
                    continue
                if self._project.is_generated_unit(unit):
                    continue
            if (pattern is None or pattern.search(unit.prefilter_text) is not None) and (tree := unit.tree) is not None:
                _collect_references(target, tree, tracked)

    def _references_for(self, names: Iterable[str]) -> _References:
        if self.references is not None:
            return self.references
        missing = frozenset(names) - self._partial_ref_names
        if not missing:
            return self._partial_refs
        if len(self._partial_ref_names) + len(missing) > _FULL_REF_SCAN_THRESHOLD:
            return self._references()
        self._scan_references(self._partial_refs, missing)
        self._partial_ref_names.update(missing)
        return self._partial_refs

    def _references(self) -> _References:
        if self.references is None:
            self._load_all_classes()
            references = _References()
            if tracked := self._tracked_exception_names():
                self._scan_references(references, tracked)
            self.references = references
        return self.references

    def _tracked_exception_names(self) -> frozenset[str]:
        tracked = {name for name in self._classes if self._exception_ancestry(name, 0)}
        for name in tuple(tracked):
            tracked.update(self.ancestors(name))
        return frozenset(tracked)

    def exception_class(self, name: str) -> ExceptionClass | None:
        self._ensure_class_def(name)
        found = self._classes.get(name, ())
        if len(found) != 1 or not self._exception_ancestry(name, 0):
            return None
        return found[0]

    def ancestors(self, name: str) -> tuple[str, ...]:
        self._ensure_class_def(name)
        seen: dict[str, None] = {}
        pending = list(self._classes[name][0].bases) if name in self._classes else []
        while pending and len(seen) < _MAX_DEPTH:
            base = pending.pop()
            if base in seen or base in _BUILTIN_EXCEPTIONS:
                continue
            seen[base] = None
            self._ensure_class_def(base)
            pending.extend(self._classes[base][0].bases if len(self._classes.get(base, ())) == 1 else ())
        return tuple(seen)

    def framework_protocol(self, name: str) -> bool:
        ancestors = self.ancestors(name)
        refs = self._references_for((name, *ancestors))
        return name in refs.framework_mapped or (
            name not in refs.named and any(base in refs.framework_mapped for base in ancestors)
        )

    def handled(self, name: str) -> bool:
        ancestors = self.ancestors(name)
        refs = self._references_for((name, *ancestors))
        return name in refs.named or any(base in refs.named for base in ancestors)

    def _exception_ancestry(self, name: str, depth: int) -> bool:
        self._ensure_class_def(name)
        found = self._classes.get(name, ())
        if depth > _MAX_DEPTH or len(found) != 1 or not found[0].bases:
            return False
        bases = found[0].bases
        return all(base in _BUILTIN_EXCEPTIONS or self._exception_ancestry(base, depth + 1) for base in bases)


_CACHE: WeakKeyDictionary[ProjectIndexSet, ExceptionClassFacts] = WeakKeyDictionary()


def exception_class_facts(context: PythonFileContext) -> ExceptionClassFacts:
    project = context.session.project
    if project is None:
        return _single_facts(context.path, context.tree, context.source)
    if (cached := _CACHE.get(project)) is None:
        units = tuple(
            unit for unit in project.source_units if not (is_test_path(unit.path) or is_test_support_path(unit.path))
        )
        cached = ExceptionClassFacts(_units=units, _class_units=units, _project=project)
        _CACHE[project] = cached
    return cached


def plain_body(node: ast.ClassDef) -> bool:
    return all(
        isinstance(member, ast.Pass) or (isinstance(member, ast.Expr) and isinstance(member.value, ast.Constant))
        for member in node.body
    )


def _single_facts(path: Path, tree: ast.Module | None, source: str) -> ExceptionClassFacts:
    classes: dict[str, list[ExceptionClass]] = {}
    subclassed: set[str] = set()
    single_trees: tuple[tuple[str, ast.Module], ...] = ()
    if tree is not None and not (is_test_path(path) or is_test_support_path(path) or is_generated(path, source)):
        _collect_classes(classes, subclassed, path, tree)
        single_trees = ((source, tree),)
    return ExceptionClassFacts(
        _classes=classes,
        _subclassed=subclassed,
        _single_trees=single_trees,
        _all_classes_loaded=True,
    )


def _collect_classes(
    classes: dict[str, list[ExceptionClass]],
    subclassed: set[str],
    path: Path,
    tree: ast.Module,
) -> None:
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = tuple(name for base in node.bases if (name := reference_name(base)) is not None)
            subclassed.update(bases)
            if len(bases) == len(node.bases):
                classes.setdefault(node.name, []).append(ExceptionClass(path, node, bases))


def _tracked_pattern(tracked: frozenset[str]) -> re.Pattern[str] | None:
    if not all(name.isascii() for name in tracked):
        return None
    return re.compile(r"\b(?:" + "|".join(re.escape(name) for name in sorted(tracked)) + r")\b")


def _collect_references(facts: _References, tree: ast.Module, tracked: frozenset[str]) -> None:
    ignored: set[int] = set()
    candidates: list[tuple[int, str]] = []
    for node in walk_ast(tree):
        ignored.update(_unnamed_positions(node, facts))
        if isinstance(node, ast.Name | ast.Attribute) and (name := reference_name(node)) in tracked:
            candidates.append((id(node), name))
    facts.named.update(name for node_id, name in candidates if node_id not in ignored)


def _unnamed_positions(node: ast.AST, facts: _References) -> Iterator[int]:
    match node:
        case ast.Raise(exc=ast.Name() | ast.Attribute() as raised):
            yield id(raised)
        case ast.Call(func=ast.Name() | ast.Attribute() as func, args=[first, *_]) if (
            reference_name(func) in _HANDLER_REGISTRATIONS
        ):
            yield id(func)
            if (registered := reference_name(first)) is not None:
                facts.framework_mapped.add(registered)
        case ast.Call(func=ast.Name() | ast.Attribute() as func):
            yield id(func)
        case ast.ClassDef(bases=bases):
            yield from (id(base) for base in bases)
        case ast.If(body=body, orelse=orelse):
            facts.guard_raised.update(_guard_raised_names((*body, *orelse)))
        case ast.FunctionDef() | ast.AsyncFunctionDef():
            yield from _annotation_positions(node)
            if any("validator" in (reference_name(_decorator(item)) or "") for item in node.decorator_list):
                facts.raised_in_validator.update(_raised_names(node))
        case ast.AnnAssign(annotation=annotation):
            yield from (id(item) for item in walk_ast(annotation))
        case _:
            pass


def _guard_raised_names(branch: Iterable[ast.stmt]) -> Iterator[str]:
    for statement in branch:
        if isinstance(statement, ast.Raise) and statement.exc is not None and statement.cause is None:
            name = reference_name(_decorator(statement.exc))
            if name is not None:
                yield name


def _annotation_positions(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[int]:
    arguments = function.args
    annotations = [
        argument.annotation
        for argument in (
            *arguments.posonlyargs,
            *arguments.args,
            *arguments.kwonlyargs,
            arguments.vararg,
            arguments.kwarg,
        )
        if argument is not None and argument.annotation is not None
    ]
    if function.returns is not None:
        annotations.append(function.returns)
    for annotation in annotations:
        yield from (id(item) for item in walk_ast(annotation))


def _decorator(expression: ast.expr) -> ast.expr:
    return expression.func if isinstance(expression, ast.Call) else expression


def _raised_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[str]:
    for node in walk_ast(function):
        if isinstance(node, ast.Raise) and node.exc is not None:
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if (name := reference_name(target)) is not None:
                yield name
