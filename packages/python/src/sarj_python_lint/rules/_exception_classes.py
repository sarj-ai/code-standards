from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path
import re
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint.rules._ast_names import terminal_name as reference_name
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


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
    classes: dict[str, list[ExceptionClass]] = field(default_factory=dict)
    subclassed: set[str] = field(default_factory=set)
    trees: list[tuple[str, ast.Module]] = field(default_factory=list)
    references: _References | None = None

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

    def _references(self) -> _References:
        if self.references is None:
            references = _References()
            if tracked := self._tracked_exception_names():
                pattern = _tracked_pattern(tracked)
                for source, tree in self.trees:
                    if pattern is None or pattern.search(source) is not None:
                        _collect_references(references, tree, tracked)
            self.references = references
        return self.references

    def _tracked_exception_names(self) -> frozenset[str]:
        tracked = {name for name in self.classes if self._exception_ancestry(name, 0)}
        for name in tuple(tracked):
            tracked.update(self.ancestors(name))
        return frozenset(tracked)

    def exception_class(self, name: str) -> ExceptionClass | None:
        found = self.classes.get(name, ())
        if len(found) != 1 or not self._exception_ancestry(name, 0):
            return None
        return found[0]

    def ancestors(self, name: str) -> tuple[str, ...]:
        seen: list[str] = []
        pending = list(self.classes[name][0].bases) if name in self.classes else []
        while pending and len(seen) < _MAX_DEPTH:
            base = pending.pop()
            if base in seen or base in _BUILTIN_EXCEPTIONS:
                continue
            seen.append(base)
            pending.extend(self.classes[base][0].bases if len(self.classes.get(base, ())) == 1 else ())
        return tuple(seen)

    def framework_protocol(self, name: str) -> bool:
        return name in self.framework_mapped or (
            name not in self.named and any(base in self.framework_mapped for base in self.ancestors(name))
        )

    def handled(self, name: str) -> bool:
        return name in self.named or any(base in self.named for base in self.ancestors(name))

    def _exception_ancestry(self, name: str, depth: int) -> bool:
        found = self.classes.get(name, ())
        if depth > _MAX_DEPTH or len(found) != 1 or not found[0].bases:
            return False
        bases = found[0].bases
        return all(base in _BUILTIN_EXCEPTIONS or self._exception_ancestry(base, depth + 1) for base in bases)


_CACHE: WeakKeyDictionary[ProjectIndexSet, ExceptionClassFacts] = WeakKeyDictionary()


def exception_class_facts(context: PythonFileContext) -> ExceptionClassFacts:
    project = context.session.project
    if project is None:
        return _facts(((context.path, context.tree, context.source),))
    if (cached := _CACHE.get(project)) is None:
        cached = _facts((unit.path, unit.tree, unit.source) for unit in project.source_units)
        _CACHE[project] = cached
    return cached


def plain_body(node: ast.ClassDef) -> bool:
    return all(
        isinstance(member, ast.Pass) or (isinstance(member, ast.Expr) and isinstance(member.value, ast.Constant))
        for member in node.body
    )


def _facts(units: Iterable[tuple[Path, ast.Module | None, str]]) -> ExceptionClassFacts:
    facts = ExceptionClassFacts()
    for path, tree, source in units:
        if tree is not None and not (is_test_path(path) or is_test_support_path(path) or is_generated(path, source)):
            _collect(facts, path, tree, source)
    return facts


def _collect(facts: ExceptionClassFacts, path: Path, tree: ast.Module, source: str) -> None:
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            bases = tuple(name for base in node.bases if (name := reference_name(base)) is not None)
            facts.subclassed.update(bases)
            if len(bases) == len(node.bases):
                facts.classes.setdefault(node.name, []).append(ExceptionClass(path, node, bases))
    facts.trees.append((source, tree))


def _tracked_pattern(tracked: frozenset[str]) -> re.Pattern[str] | None:
    if not all(name.isascii() for name in tracked):
        return None
    return re.compile("|".join(re.escape(name) for name in sorted(tracked)))


def _collect_references(facts: _References, tree: ast.Module, tracked: frozenset[str]) -> None:
    ignored: set[int] = set()
    candidates: list[tuple[int, str]] = []
    for node in ast.walk(tree):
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
            yield from (id(item) for item in ast.walk(annotation))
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
        yield from (id(item) for item in ast.walk(annotation))


def _decorator(expression: ast.expr) -> ast.expr:
    return expression.func if isinstance(expression, ast.Call) else expression


def _raised_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[str]:
    for node in ast.walk(function):
        if isinstance(node, ast.Raise) and node.exc is not None:
            target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            if (name := reference_name(target)) is not None:
                yield name
