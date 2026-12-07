from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._enum_declarations import class_enum_members
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet


if TYPE_CHECKING:
    from sarj_python_lint.rules._project_index import SymbolRef


_ENUM_BASES = frozenset({"enum.Enum", "enum.StrEnum", "enum.IntEnum"})
_ENUM_DECORATORS = frozenset({"enum.unique", "enum.verify", "typing.final", "typing_extensions.final"})
_MAX_DEPTH = 8

_EXAMPLE_TYPES = """\
from collections.abc import Mapping
from enum import StrEnum

class ClientCallStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"

class CallStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"

class BatchCall:
    status: ClientCallStatus
"""

_REJECT = (
    _EXAMPLE_TYPES
    + """

def batch_status(batch_call: BatchCall) -> CallStatus:
    return CallStatus(batch_call.status.value)
"""
)

_ACCEPT = (
    _EXAMPLE_TYPES
    + """

CALL_STATUS: Mapping[ClientCallStatus, CallStatus] = {
    ClientCallStatus.COMPLETED: CallStatus.COMPLETED,
    ClientCallStatus.FAILED: CallStatus.FAILED,
}

def batch_status(batch_call: BatchCall) -> CallStatus:
    return CALL_STATUS[batch_call.status]
"""
)


@dataclass(frozen=True, slots=True)
class _Class:
    node: ast.ClassDef
    facts: AnnotationOrigins


@final
class NoEnumValueBridge(ProjectRule):
    id = "no-enum-value-bridge"
    code = "SARJ784"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Convert between distinct enums with a shared type or a total mapping.",
        rationale=(
            "A value-based conversion couples two enum declarations. Adding a member can make the conversion "
            "raise ValueError at runtime while type checking still passes."
        ),
        remediation=(
            "Share one enum when both declarations are under your control. At a generated or third-party client "
            "boundary, convert once in its adapter with a total Mapping[SourceEnum, TargetEnum] (SARJ600)."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires one positional argument ending in `.value` and proof of two distinct standard enum subclasses.",
            (
                "Uses local declarations, indexed imports and re-exports, declared parameter and field types, "
                "local assignments, class patterns, and named enum members. Abstains on ambiguous types and unindexed clients."
            ),
            "Skips generated diagnostic sites. Generated declarations in the project index can prove either type.",
            (
                "Skips narrowing to a proper subset when both enum value sets can be read from literal declarations. "
                "In test functions, skips a conversion that is the right operand of a single `is` or `==` assertion."
            ),
        ),
        examples=(
            RuleExample(
                example_id="batch-call-status-by-value",
                title="A batch call status is converted by its value",
                outcome=ExampleOutcome.MATCH,
                files=(ExampleFile.python("adapter.py", _REJECT),),
                focus_path=PurePosixPath("adapter.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="batch-call-status-mapping",
                title="The adapter maps each client call status",
                outcome=ExampleOutcome.NO_MATCH,
                files=(ExampleFile.python("adapter.py", _ACCEPT),),
                focus_path=PurePosixPath("adapter.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or context.has_wildcard_import or context.dynamic_namespace:
            return []
        calls = [
            (call, owner) for call in context.nodes(ast.Call) if (owner := _value_argument_owner(call)) is not None
        ]
        if not calls:
            return []
        resolver = _ClassResolver(context)
        return [finding for call, owner in calls if (finding := _finding(call, owner, resolver)) is not None]


def _value_argument_owner(call: ast.Call) -> ast.expr | None:
    match call:
        case ast.Call(args=[ast.Attribute(value=owner, attr="value")], keywords=[]):
            return owner
        case _:
            return None


def _finding(call: ast.Call, owner: ast.expr, resolver: _ClassResolver) -> Diagnostic | None:
    target = resolver.reference(call.func, resolver.local, call.func, runtime=True)
    if target is None or not resolver.is_enum(target):
        return None
    source = resolver.value_type(owner)
    if (
        source is None
        or source == target
        or not resolver.is_enum(source)
        or _is_expected_operand(call, resolver.local)
        or _narrows_enum(source, target)
    ):
        return None
    source_name = source.node.name
    target_name = target.node.name
    if source_name == target_name:
        source_name = resolver.qualified_name(source)
        target_name = resolver.qualified_name(target)
    return Diagnostic(
        path=resolver.local.context.path,
        line=call.lineno,
        col=call.col_offset + 1,
        code=NoEnumValueBridge.code,
        severity=Severity.ERROR,
        message=(
            f"Converting '{source_name}' to '{target_name}' by value couples their members. "
            f"Share one enum or map every member once in the client adapter "
            f"with Mapping[{source_name}, {target_name}] (SARJ600)."
        ),
    )


def _is_expected_operand(call: ast.Call, facts: AnnotationOrigins) -> bool:
    context = facts.context
    if not is_test_path(context.path):
        return False
    comparison = context.parents.get(call)
    match comparison:
        case ast.Compare(ops=[ast.Eq() | ast.Is()], comparators=[expected]) if expected is call:
            parent = context.parents.get(comparison)
            scope = facts.provenance.scope(call)
            return (
                isinstance(parent, ast.Assert)
                and parent.test is comparison
                and isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
                and scope.name.startswith("test_")
            )
        case _:
            return False


def _narrows_enum(source: _Class, target: _Class) -> bool:
    target_values = _literal_enum_values(target)
    if not target_values:
        return False
    source_values = _literal_enum_values(source)
    return source_values is not None and target_values < source_values


def _literal_enum_values(model: _Class) -> frozenset[str | int] | None:
    base = _literal_enum_base(model)
    if base not in _ENUM_BASES:
        return None
    values: set[str | int] = set()
    for statement in model.node.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=value)) if not name.startswith("_"):
                if (isinstance(value, str) and base != "enum.IntEnum") or (
                    isinstance(value, int) and base != "enum.StrEnum"
                ):
                    values.add(value)
                else:
                    return None
            case ast.Expr(value=ast.Constant(value=str())):
                continue
            case ast.FunctionDef(name=name, decorator_list=[decorator]) if (
                not name.startswith("_")
                and name not in {"name", "value"}
                and model.facts.builtin(decorator, "property", decorator)
            ):
                continue
            case _:
                return None
    return frozenset(values)


def _literal_enum_base(model: _Class) -> str | None:
    match model.node.bases:
        case [base]:
            return model.facts.qualified(base, base)
        case [mixin, base] if model.facts.qualified(base, base) == "enum.Enum":
            if model.facts.builtin(mixin, "str", mixin):
                return "enum.StrEnum"
            if model.facts.builtin(mixin, "int", mixin):
                return "enum.IntEnum"
        case _:
            return None
    return None


@final
class _ClassResolver:
    def __init__(self, context: PythonFileContext) -> None:
        self.local = AnnotationOrigins(context)
        self.project = context.session.project
        self.modules: dict[str, AnnotationOrigins | None] = {}
        if self.project is not None and (unit := self.project.unit(context.path)) is not None and unit.module:
            self.modules[unit.module] = self.local

    def qualified_name(self, model: _Class) -> str:
        path = model.facts.context.path
        unit = self.project.unit(path) if self.project is not None else None
        module = unit.module if unit is not None and unit.module is not None else path.stem
        return f"{module}.{model.node.name}"

    def reference(
        self, node: ast.expr, facts: AnnotationOrigins, at: ast.AST, *, runtime: bool = False
    ) -> _Class | None:
        root = node
        while isinstance(root, ast.Attribute):
            root = root.value
        if not isinstance(root, ast.Name) or root.id in facts.provenance.mutated | facts.provenance.external_bindings:
            return None
        binding = facts.provenance.runtime_binding(root.id, at) if runtime else facts.binding(root.id, at)
        if isinstance(binding, ast.ClassDef) and root is node:
            return _Class(binding, facts)
        if isinstance(binding, ast.alias) and isinstance(node, ast.Name | ast.Attribute):
            return self._imported(self._import_symbol(node, binding, facts))
        return None

    def _import_symbol(
        self, node: ast.Name | ast.Attribute, binding: ast.alias, facts: AnnotationOrigins
    ) -> SymbolRef | None:
        if self.project is None or (unit := self.project.unit(facts.context.path)) is None:
            return None
        statement = facts.context.parents.get(binding)
        if isinstance(statement, ast.Import | ast.ImportFrom):
            return ProjectIndexSet.imported_symbol(unit, node, statement)
        return None

    def _imported(self, symbol: SymbolRef | None) -> _Class | None:
        for _ in range(_MAX_DEPTH):
            if symbol is None or (facts := self._module(symbol.module)) is None:
                return None
            context = facts.context
            if symbol.name in facts.provenance.mutated | facts.provenance.external_bindings:
                return None
            match facts.provenance.bindings.get(context.tree, {}).get(symbol.name, ()):
                case [ast.ClassDef() as declaration]:
                    return _Class(declaration, facts)
                case [ast.alias() as binding]:
                    symbol = self._import_symbol(ast.Name(id=symbol.name, ctx=ast.Load()), binding, facts)
                case _:
                    return None
        return None

    def _module(self, name: str) -> AnnotationOrigins | None:
        if name not in self.modules:
            self.modules[name] = None
            if self.project is not None and (unit := self.project.source_unit(name)) is not None:
                context = PythonFileContext(unit.path, unit.source, self.local.context.session)
                if context.tree is not None and not context.has_wildcard_import and not context.dynamic_namespace:
                    self.modules[name] = AnnotationOrigins(context)
        return self.modules[name]

    def is_enum(self, model: _Class, *, depth: int = 0) -> bool:
        if depth >= _MAX_DEPTH or model.node.keywords:
            return False
        for decorator in model.node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if model.facts.qualified(target, target) not in _ENUM_DECORATORS:
                return False
        return any(self._enum_base(base, model.facts, depth) for base in model.node.bases)

    def _enum_base(self, base: ast.expr, facts: AnnotationOrigins, depth: int) -> bool:
        if facts.qualified(base, base) in _ENUM_BASES:
            return True
        parent = self.reference(base, facts, base)
        return parent is not None and self.is_enum(parent, depth=depth + 1)

    def value_type(self, node: ast.expr, *, depth: int = 0) -> _Class | None:
        if depth >= _MAX_DEPTH:
            return None
        match node:
            case ast.Name():
                return self._bound_type(node, depth)
            case ast.Attribute(value=receiver, attr=field):
                return self._attribute_type(receiver, field, depth)
            case ast.Call(func=callee):
                return self.reference(callee, self.local, callee, runtime=True)
            case _:
                return None

    def _bound_type(self, node: ast.Name, depth: int) -> _Class | None:
        context = self.local.context
        provenance = self.local.provenance
        if node.id in provenance.mutated | provenance.external_bindings:
            return None
        match provenance.runtime_binding(node.id, node):
            case ast.arg(annotation=ast.expr() as annotation) as argument:
                parameters = context.parents.get(argument)
                if isinstance(parameters, ast.arguments) and argument not in {parameters.vararg, parameters.kwarg}:
                    return self._annotation_type(annotation, self.local)
            case ast.Name() as binding:
                if (value := provenance.assignment_value(binding, node)) is not None:
                    if isinstance(statement := context.parents.get(binding), ast.AnnAssign):
                        return self._annotation_type(statement.annotation, self.local)
                    return self.value_type(value, depth=depth + 1)
            case ast.MatchAs(pattern=ast.MatchClass(cls=cls)) as pattern:
                if _in_match_case(pattern, node, context):
                    return self.reference(cls, self.local, cls, runtime=True)
            case _:
                pass
        return None

    def _attribute_type(self, receiver: ast.expr, field: str, depth: int) -> _Class | None:
        if (model := self.value_type(receiver, depth=depth + 1)) is not None:
            fields = [
                statement.annotation
                for statement in model.node.body
                if isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == field
            ]
            if len(fields) == 1:
                return self._annotation_type(fields[0], model.facts)
        declaration = self.reference(receiver, self.local, receiver, runtime=True)
        if declaration is not None and self.is_enum(declaration) and field in class_enum_members(declaration.node):
            return declaration
        return None

    def _annotation_type(self, annotation: ast.expr, facts: AnnotationOrigins) -> _Class | None:
        members = [
            member
            for member in facts.context.annotation_semantics.transparent_members(annotation)
            if not (isinstance(member, ast.Constant) and member.value is None)
        ]
        return self.reference(members[0], facts, annotation) if len(members) == 1 else None


def _in_match_case(pattern: ast.MatchAs, node: ast.Name, context: PythonFileContext) -> bool:
    parent = context.parents.get(pattern)
    while isinstance(parent, ast.pattern):
        parent = context.parents.get(parent)
    return isinstance(parent, ast.match_case) and context.static_resource_provenance.contains(parent, node)
