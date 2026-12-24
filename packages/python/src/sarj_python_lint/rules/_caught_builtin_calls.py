from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass, field
from functools import cached_property
import re
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._store_writes import own_nodes
from sarj_python_lint.rules._test_composition import direct_nodes


if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
    from sarj_python_lint.rules._store_writes import Function


BUILTIN_ERRORS = frozenset({"PermissionError", "RuntimeError", "TypeError", "ValueError"})
_EXIT_ERRORS = frozenset({"click.exceptions.Exit", "typer.Exit"})
_VALIDATORS = frozenset(
    {
        "pydantic.AfterValidator",
        "pydantic.BeforeValidator",
        "pydantic.PlainValidator",
        "pydantic.WrapValidator",
        "pydantic.functional_validators.AfterValidator",
        "pydantic.functional_validators.BeforeValidator",
        "pydantic.functional_validators.PlainValidator",
        "pydantic.functional_validators.WrapValidator",
    }
)
_VALIDATOR_DECORATORS = frozenset(
    {
        "pydantic.field_validator",
        "pydantic.model_validator",
        "pydantic.root_validator",
        "pydantic.validator",
        "pydantic.functional_validators.field_validator",
        "pydantic.functional_validators.model_validator",
    }
)


@dataclass(frozen=True, slots=True)
class _TargetScope:
    path: Path
    module: str | None


@dataclass
class CaughtBuiltinCalls:
    caught: dict[Function, set[str]] = field(default_factory=dict)
    _eager_validators: set[Function] | None = None
    _project: ProjectIndexSet | None = None
    _session: AnalysisSession | None = None
    _indexer: _CallerIndex | None = None
    _scanned_catches: set[Path] = field(default_factory=set)

    @cached_property
    def validators(self) -> set[Function]:
        if self._eager_validators is not None:
            return self._eager_validators
        if self._project is None or self._session is None or self._indexer is None:
            return set()
        return self._indexer.collect_validators(
            [
                PythonFileContext(unit.path, unit.source, self._session)
                for unit in self._project.source_units
                if not is_test_path(unit.path)
                and not is_test_support_path(unit.path)
                and self._project.unit_may_contain_any(unit, _VALIDATOR_TOKENS)
                and unit.tree is not None
            ]
        )

    def scan_catches(
        self,
        *,
        scope: _TargetScope | None,
        targets: AbstractSet[str] | None,
    ) -> None:
        if self._project is None or self._session is None or self._indexer is None:
            return
        pattern = _name_pattern(targets)
        bytes_pattern = _name_bytes_pattern(targets)
        contexts: list[PythonFileContext] = []
        for unit in self._project.source_units:
            if unit.path in self._scanned_catches or not _is_candidate_caller(
                self._project,
                unit,
                scope=scope,
                bytes_pattern=bytes_pattern,
                pattern=pattern,
            ):
                continue
            self._scanned_catches.add(unit.path)
            contexts.append(PythonFileContext(unit.path, unit.source, self._session))
        if contexts:
            self._indexer.collect_catches(contexts, self.caught)


_VALIDATOR_TOKENS = ("validator", "Validator")
_BUILTIN_ERROR_TOKENS = tuple(sorted(BUILTIN_ERRORS))


def _name_pattern(targets: AbstractSet[str] | None) -> re.Pattern[str] | None:
    if not targets or not all(name.isascii() for name in targets):
        return None
    return re.compile("|".join(re.escape(name) for name in sorted(targets)))


def _name_bytes_pattern(targets: AbstractSet[str] | None) -> re.Pattern[bytes] | None:
    if not targets or not all(name.isascii() for name in targets):
        return None
    return re.compile("|".join(re.escape(name) for name in sorted(targets)).encode("ascii"))


def _is_candidate_caller(
    project: ProjectIndexSet,
    unit: SourceUnit,
    *,
    scope: _TargetScope | None,
    bytes_pattern: re.Pattern[bytes] | None,
    pattern: re.Pattern[str] | None,
) -> bool:
    if (
        not _is_production_catch_unit(project, unit)
        or (
            bytes_pattern is not None
            and pattern is not None
            and not project.unit_may_match_regex(unit, bytes_pattern, pattern)
        )
        or not _imports_target(project, unit, scope)
    ):
        return False
    return unit.tree is not None


def _is_production_catch_unit(project: ProjectIndexSet, unit: SourceUnit) -> bool:
    return (
        not is_test_path(unit.path)
        and not is_test_support_path(unit.path)
        and project.unit_may_contain_all(unit, ("except",))
        and project.unit_may_contain_any(unit, _BUILTIN_ERROR_TOKENS)
    )


def _imports_target(project: ProjectIndexSet, unit: SourceUnit, scope: _TargetScope | None) -> bool:
    if scope is None or unit.path == scope.path:
        return True
    if scope.module is None:
        return False
    leaf = scope.module.rpartition(".")[2]
    if leaf and not project.unit_may_contain_all(unit, ("import", leaf)):
        return False
    return any(imported.module == scope.module for imported in unit.imports.values())


_CACHE: WeakKeyDictionary[ProjectIndexSet, CaughtBuiltinCalls] = WeakKeyDictionary()


def caught_builtin_calls(context: PythonFileContext, *, targets: AbstractSet[str] | None = None) -> CaughtBuiltinCalls:
    project = context.session.project
    if project is None:
        return _CallerIndex(context.session).collect([context])
    if (cached := _CACHE.get(project)) is None:
        cached = CaughtBuiltinCalls(
            _project=project,
            _session=context.session,
            _indexer=_CallerIndex(context.session),
        )
        _CACHE[project] = cached
    target = project.unit(context.path)
    scope = _TargetScope(target.path, target.module) if target is not None else None
    cached.scan_catches(scope=scope, targets=targets)
    return cached


def _has_catch_evidence(source: str) -> bool:
    return "except" in source and any(error in source for error in BUILTIN_ERRORS)


def _has_validator_evidence(source: str) -> bool:
    return "validator" in source or "Validator" in source


def builtin_error_name(node: ast.expr, facts: AnnotationOrigins) -> str | None:
    if isinstance(node, ast.Name) and node.id in BUILTIN_ERRORS and facts.builtin(node, node.id, node):
        return node.id
    qualified = facts.qualified(node, node)
    if qualified is not None and qualified.startswith("builtins."):
        name = qualified.removeprefix("builtins.")
        return name if name in BUILTIN_ERRORS else None
    return None


def _validator_decorator(decorator: ast.expr, facts: AnnotationOrigins) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    return facts.qualified(target, target) in _VALIDATOR_DECORATORS


class _CallerIndex:
    def __init__(self, session: AnalysisSession) -> None:
        self._session: AnalysisSession = session
        self._origins: dict[Path, AnnotationOrigins] = {}

    def collect(self, contexts: Sequence[PythonFileContext]) -> CaughtBuiltinCalls:
        caught: dict[Function, set[str]] = {}
        self.collect_catches(contexts, caught)
        return CaughtBuiltinCalls(caught=caught, _eager_validators=self.collect_validators(contexts))

    def collect_catches(self, contexts: Sequence[PythonFileContext], caught: dict[Function, set[str]]) -> None:
        for context in contexts:
            if context.tree is None or context.generated or not _has_catch_evidence(context.source):
                continue
            facts = self._facts(context)
            if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
                continue
            self._record_catches(facts, caught)

    def collect_validators(self, contexts: Sequence[PythonFileContext]) -> set[Function]:
        callbacks: dict[Function, AnnotationOrigins] = {}
        for context in contexts:
            if context.tree is None or context.generated or not _has_validator_evidence(context.source):
                continue
            facts = self._facts(context)
            if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
                continue
            callbacks.update(self._validator_callbacks(facts))
        validators = set(callbacks)
        for function, facts in callbacks.items():
            validators.update(
                callee
                for call in direct_nodes(function)
                if isinstance(call, ast.Call) and (callee := self._resolve(call.func, facts)) is not None
            )
        return validators

    def _facts(self, context: PythonFileContext) -> AnnotationOrigins:
        if (found := self._origins.get(context.path)) is None:
            found = AnnotationOrigins(context)
            self._origins[context.path] = found
        return found

    def _record_catches(self, facts: AnnotationOrigins, caught_map: dict[Function, set[str]]) -> None:
        for statement in facts.context.nodes(ast.Try):
            caught = _caught_classes(statement, facts)
            if not caught:
                continue
            for call in _try_calls(statement):
                callee = self._resolve(call.func, facts)
                if callee is not None and _executes_call(call, callee, facts):
                    discharged = _discharged_membership_error(statement, call, callee, facts)
                    caught_map.setdefault(callee, set()).update(caught - {discharged})

    def _validator_callbacks(self, facts: AnnotationOrigins) -> dict[Function, AnnotationOrigins]:
        if "validator" not in facts.context.source and "Validator" not in facts.context.source:
            return {}
        callbacks = {
            function: facts
            for function in facts.context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if any(_validator_decorator(decorator, facts) for decorator in function.decorator_list)
        }
        for call in facts.context.nodes(ast.Call):
            if not call.args or facts.qualified(call.func, call) not in _VALIDATORS:
                continue
            callback = self._resolve(call.args[0], facts)
            if callback is not None:
                callbacks[callback] = self._definition_facts(callback, facts)
        return callbacks

    def _definition_facts(self, function: Function, fallback: AnnotationOrigins) -> AnnotationOrigins:
        return next((origins for origins in self._origins.values() if function in origins.context.parents), fallback)

    def _resolve(self, expression: ast.expr, facts: AnnotationOrigins) -> Function | None:
        match expression:
            case ast.Name(id=local) | ast.Attribute(value=ast.Name(id=local)):
                if local in facts.provenance.mutated or local in facts.provenance.external_bindings:
                    return None
                binding = facts.provenance.runtime_binding(local, expression)
            case _:
                return None
        match expression, binding:
            case ast.Name(), ast.FunctionDef() | ast.AsyncFunctionDef() as function:
                return function
            case ast.Attribute(attr=method), ast.ClassDef() as owner:
                return _class_method(owner, method, facts)
            case ast.Attribute(attr=method), ast.arg() as receiver:
                owner = _receiver_class(receiver, expression, facts)
                return _class_method(owner, method, facts) if owner is not None else None
            case _, ast.alias():
                return self._imported_function(expression, facts)
            case _:
                return None

    def _imported_function(self, expression: ast.expr, facts: AnnotationOrigins) -> Function | None:
        project = self._session.project
        if project is None or (unit := project.unit(facts.context.path)) is None:
            return None
        if (symbol := project.resolve(unit, expression)) is None or not symbol.name:
            return None
        if (owner := project.source_unit(symbol.module)) is None or owner.tree is None:
            return None
        provider = self._facts(PythonFileContext(owner.path, owner.source, self._session))
        if provider.context.generated or provider.provenance.wildcard or provider.provenance.dynamic_namespace:
            return None
        return _unique_function(provider.provenance.bindings.get(owner.tree, {}).get(symbol.name, ()))


def _try_calls(statement: ast.Try) -> list[ast.Call]:
    return [
        node
        for branch in statement.body
        if not isinstance(branch, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        for node in own_nodes(branch)
        if isinstance(node, ast.Call)
    ]


def _caught_classes(statement: ast.Try, facts: AnnotationOrigins) -> set[str]:
    caught: set[str] = set()
    for handler in statement.handlers:
        if handler.type is None or _unconditional_handler(handler.type, facts):
            break
        if _passes_through(handler):
            continue
        choices = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        names = {builtin_error_name(choice, facts) for choice in choices}
        if None in names and handler.name is None and _exits_command(handler, facts):
            continue
        caught.update(name for name in names if name is not None)
    return caught


def _exits_command(handler: ast.ExceptHandler, facts: AnnotationOrigins) -> bool:
    last = handler.body[-1]
    if any(
        isinstance(node, ast.Return | ast.Continue | ast.Break | ast.Raise) and node is not last
        for node in own_nodes(handler)
    ):
        return False
    match last:
        case ast.Raise(exc=ast.Call(func=target) | (ast.Name() | ast.Attribute() as target)):
            return (
                isinstance(target, ast.Name) and target.id == "SystemExit" and facts.builtin(target, target.id, target)
            ) or facts.qualified(target, target) in _EXIT_ERRORS
        case ast.Expr(value=ast.Call(func=target)):
            return facts.qualified(target, target) == "sys.exit"
        case _:
            return False


def _unconditional_handler(exception: ast.expr, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(exception, ast.Name)
        and exception.id in {"Exception", "BaseException"}
        and facts.builtin(exception, exception.id, exception)
    )


def _passes_through(handler: ast.ExceptHandler) -> bool:
    return any(
        isinstance(node, ast.Raise)
        and (node.exc is None or (isinstance(node.exc, ast.Name) and node.exc.id == handler.name))
        for node in own_nodes(handler)
    )


def _executes_call(call: ast.Call, function: Function, facts: AnnotationOrigins) -> bool:
    return not isinstance(function, ast.AsyncFunctionDef) or isinstance(facts.context.parents.get(call), ast.Await)


def _discharged_membership_error(
    protected: ast.Try, call: ast.Call, function: Function, facts: AnnotationOrigins
) -> str | None:
    if function not in facts.context.parents or not isinstance(call.func, ast.Name) or not call.args:
        return None
    caller_guard = facts.context.parents.get(protected)
    if not isinstance(caller_guard, ast.If) or protected not in caller_guard.body:
        return None
    guard = function.body[0]
    arguments = [*function.args.posonlyargs, *function.args.args]
    if not arguments or not isinstance(guard, ast.If) or guard.orelse:
        return None
    collection = _rejected_collection(guard.test, arguments[0].arg)
    if (
        collection is None
        or not _caller_checks_membership(caller_guard.test, call.args[0], collection, facts)
        or not isinstance(raised := guard.body[-1], ast.Raise)
        or raised.exc is None
        or sum(isinstance(node, ast.Raise) for node in own_nodes(function)) != 1
    ):
        return None
    return builtin_error_name(raised.exc.func if isinstance(raised.exc, ast.Call) else raised.exc, facts)


def _rejected_collection(test: ast.expr, parameter: str) -> ast.Name | None:
    match test:
        case ast.Compare(left=ast.Name(id=name), ops=[ast.NotIn()], comparators=[ast.Name() as collection]):
            return collection if name == parameter else None
        case _:
            return None


def _caller_checks_membership(
    test: ast.expr, supplied: ast.expr, collection: ast.Name, facts: AnnotationOrigins
) -> bool:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_caller_checks_membership(value, supplied, collection, facts) for value in values)
        case ast.Compare(left=subject, ops=[ast.In()], comparators=[ast.Name() as domain]):
            return (
                domain.id == collection.id
                and (binding := facts.binding(domain.id, domain)) is not None
                and facts.binding(collection.id, collection) is binding
                and ast.dump(subject) == ast.dump(supplied)
            )
        case _:
            return False


def _class_method(class_node: ast.ClassDef, name: str, facts: AnnotationOrigins) -> Function | None:
    bindings = facts.provenance.bindings.get(class_node, {}).get(name, ())
    return _unique_function(bindings) if not class_node.bases and not class_node.keywords else None


def _unique_function(bindings: tuple[ast.AST, ...]) -> Function | None:
    return (
        bindings[0] if len(bindings) == 1 and isinstance(bindings[0], ast.FunctionDef | ast.AsyncFunctionDef) else None
    )


def _receiver_class(receiver: ast.arg, expression: ast.Attribute, facts: AnnotationOrigins) -> ast.ClassDef | None:
    if receiver.arg not in {"self", "cls"}:
        return None
    scope = facts.provenance.scope(expression)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    positional = [*scope.args.posonlyargs, *scope.args.args]
    owner = facts.context.parents.get(scope)
    return owner if positional and positional[0] is receiver and isinstance(owner, ast.ClassDef) else None
