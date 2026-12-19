from __future__ import annotations

import ast
from dataclasses import dataclass
from io import StringIO
from itertools import pairwise
import tokenize
from types import MappingProxyType
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, module_rebindings, scope_bound_names
from sarj_python_lint.rules._ast_names import root_node as _root
from sarj_python_lint.rules._declared_contracts import written_attribute_roots
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._nominal_project import NominalSource
from sarj_python_lint.rules._paths import is_generated
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet


_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_VALUE_COMPATIBLE_BASES = frozenset({"StrEnum", "IntEnum"})
_VALUE_LIKE_BASES = frozenset({"str", "int"})
_SET_CONSTRUCTORS = frozenset({"frozenset", "set"})
_SAFE_INSTANCE_DECORATORS = frozenset(
    {
        "functools.cached_property",
        "pydantic.computed_field",
        "pydantic.fields.computed_field",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_FORBIDDEN_ENUM_METHODS = frozenset({"_generate_next_value_", "_missing_"})
_MAX_RESOLUTION_DEPTH = 8
_MIXIN_BASE_COUNT = 2

_EXAMPLE = """\
from enum import StrEnum

class CallbackAdjustmentReason(StrEnum):
    NONE = "none"
    MIN_WAIT = "min_wait"

class CallbackCapture:
    adjustment_reason: CallbackAdjustmentReason

def needs_quarter_hour_check(capture: CallbackCapture) -> bool:
    return capture.adjustment_reason != "none"
"""
_ACCEPT = _EXAMPLE.replace(
    'capture.adjustment_reason != "none"', "capture.adjustment_reason != CallbackAdjustmentReason.NONE"
)


@dataclass(frozen=True, slots=True)
class _Class:
    source: NominalSource
    declaration: ast.ClassDef


@dataclass(frozen=True, slots=True)
class _ResolvedEnum:
    model: _Class
    via_value: bool


@dataclass(frozen=True, slots=True)
class _ComparisonMatch:
    enum_name: str
    member_value: bool
    resolved: _ResolvedEnum | None
    literal_nodes: tuple[ast.expr, ...]


@dataclass(frozen=True, slots=True)
class _MixinSpec:
    literal_type: type[str | int]
    bases: frozenset[str]


_MIXIN_ENUM_SPECS: Mapping[str, _MixinSpec] = MappingProxyType(
    {
        "str": _MixinSpec(str, frozenset({"Enum", "StrEnum"})),
        "int": _MixinSpec(int, frozenset({"Enum", "IntEnum"})),
    }
)


@dataclass(frozen=True, slots=True)
class _SafeEnumMembers:
    literal_type: type[str | int]
    value_to_member: Mapping[str | int, str]


@dataclass(frozen=True, slots=True)
class _BoundEnum:
    expression: str
    root: str


@dataclass(frozen=True, slots=True)
class _LiteralReplacement:
    node: ast.expr
    member_name: str


@dataclass(frozen=True, slots=True)
class _SourceLayout:
    lines: tuple[str, ...]
    line_starts: tuple[int, ...]
    comment_offsets: tuple[int, ...]


@final
class NoEnumLiteralComparison(ProjectRule):
    id: str = "no-enum-literal-comparison"
    code: str = "SARJ612"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Compare enum values using named members.",
        rationale=(
            "Raw comparisons bypass the enum declaration. A typo or change to an enum member can silently leave "
            "a comparison or match arm out of sync."
        ),
        remediation=(
            "Use named enum members in comparisons, membership checks, and match arms. Parse raw input at its "
            "boundary when it needs to participate in enum dispatch. When a raw field is compared with a member's "
            "`.value`, declare the field with the enum type and compare members."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Resolves direct standard-library enum subclasses through declarations and explicit imports.",
            "Skips generated sources, custom enum equality, opaque operands, and types requiring inference.",
            (
                "Safe autofix rewrites single comparisons and literal match patterns for `StrEnum`, `(str, Enum)`, "
                "`IntEnum`, and `(int, Enum)` subclasses with unique static literal member values when the enum is "
                "already bound at runtime scope and unshadowed. Plain `Enum` subclasses, `.value` comparisons, "
                "chained comparisons, enums with `auto()`/computed/duplicate members, unmatched literals, "
                "`TYPE_CHECKING`-only bindings, and spans containing comments are reported without an autofix."
            ),
        ),
        examples={
            "raw-string": RuleExample(
                title="A raw string repeats an enum value",
                outcome=ExampleOutcome.MATCH,
                files={"case.py": _EXAMPLE},
                focus_path="case.py",
                expected_count=1,
                public=True,
                fixed_files={"case.py": _ACCEPT},
            ),
            "named-member": RuleExample(
                title="A named enum member anchors the comparison",
                outcome=ExampleOutcome.NO_MATCH,
                files={"case.py": _ACCEPT},
                focus_path="case.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or context.has_wildcard_import:
            return []
        resolver = _EnumResolution(context, tree)
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.Compare, ast.Match):
            match node:
                case ast.Compare():
                    if (matched := _comparison_match(node, resolver)) is not None:
                        fixes = (
                            ()
                            if matched.member_value
                            else resolver.build_fixes(node, matched.resolved, matched.literal_nodes)
                        )
                        findings.append(
                            self._finding(
                                context, node, matched.enum_name, member_value=matched.member_value, fixes=fixes
                            )
                        )
                case ast.Match():
                    findings.extend(self._match_findings(context, node, resolver))
        return findings

    def _match_findings(
        self, context: PythonFileContext, node: ast.Match, resolver: _EnumResolution
    ) -> list[Diagnostic]:
        patterns = [case.pattern for case in node.cases if _literal_pattern(case.pattern)]
        if not patterns or (resolved := resolver.resolve_enum_operand(node.subject)) is None:
            return []
        name = resolved.model.declaration.name
        return [
            self._finding(
                context,
                pattern,
                name,
                fixes=resolver.build_fixes(pattern, resolved, _pattern_literals(pattern)),
            )
            for pattern in patterns
        ]

    def _finding(
        self,
        context: PythonFileContext,
        node: ast.expr | ast.pattern,
        enum: str,
        *,
        member_value: bool = False,
        fixes: tuple[Fix, ...] = (),
    ) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=node.lineno,
            col=node.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"Declare the other operand as '{enum}' and compare it with the member, not its `.value`."
                if member_value
                else f"Compare '{enum}' values using named enum members."
            ),
            fixes=fixes,
        )


def _comparison_match(node: ast.Compare, resolver: _EnumResolution) -> _ComparisonMatch | None:
    single_op = len(node.ops) == 1
    for (left, right), operator in zip(pairwise((node.left, *node.comparators)), node.ops, strict=True):
        match operator:
            case ast.In() | ast.NotIn() if _literal_collection(right, resolver.context):
                if (matched := _membership_match(left, right, resolver, single_op=single_op)) is not None:
                    return matched
            case ast.Eq() | ast.NotEq():
                if (
                    matched := _equality_match(left, right, resolver, single_op=single_op)
                    or _equality_match(right, left, resolver, single_op=single_op)
                ) is not None:
                    return matched
            case _:
                continue
    return None


def _membership_match(
    left: ast.expr, right: ast.expr, resolver: _EnumResolution, *, single_op: bool
) -> _ComparisonMatch | None:
    if (resolved := resolver.resolve_enum_operand(left)) is None:
        return None
    literals = _collection_literals(right, resolver.context) if single_op and not resolved.via_value else ()
    return _ComparisonMatch(
        enum_name=resolved.model.declaration.name,
        member_value=False,
        resolved=resolved if single_op else None,
        literal_nodes=literals,
    )


def _equality_match(
    left: ast.expr, right: ast.expr, resolver: _EnumResolution, *, single_op: bool
) -> _ComparisonMatch | None:
    if _primitive_literal(right):
        if (resolved := resolver.resolve_enum_operand(left)) is None:
            return None
        return _ComparisonMatch(
            enum_name=resolved.model.declaration.name,
            member_value=False,
            resolved=resolved if single_op else None,
            literal_nodes=(right,) if single_op and not resolved.via_value else (),
        )
    if isinstance(left, ast.Attribute) and left.attr == "value" and resolver.python_operand(right):
        if (name := resolver.member_value_owner(left.value)) is None:
            return None
        return _ComparisonMatch(enum_name=name, member_value=True, resolved=None, literal_nodes=())
    return None


def _primitive_literal(node: ast.expr) -> bool:
    return _literal_value(node) is not None


def _literal_value(node: ast.expr) -> str | int | None:
    match node:
        case ast.Constant(value=str() as text):
            return text
        case ast.Constant(value=int() as number) if not isinstance(number, bool):
            return number
        case ast.UnaryOp(op=ast.USub() | ast.UAdd() as operator, operand=ast.Constant(value=int() as number)) if (
            not isinstance(number, bool)
        ):
            return -number if isinstance(operator, ast.USub) else number
        case _:
            return None


def _literal_collection(node: ast.expr, context: PythonFileContext) -> bool:
    return any(_primitive_literal(item) for item in _collection_elements(node, context))


def _collection_literals(node: ast.expr, context: PythonFileContext) -> tuple[ast.expr, ...]:
    return tuple(item for item in _collection_elements(node, context) if _primitive_literal(item))


def _collection_elements(node: ast.expr, context: PythonFileContext) -> Sequence[ast.expr]:
    match node:
        case ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts):
            return elts
        case ast.Call(
            func=ast.Name(id=ctor),
            args=[ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts)],
            keywords=[],
        ) if ctor in _SET_CONSTRUCTORS and context.imports.builtin_is_unshadowed(ctor):
            return elts
        case _:
            return ()


def _literal_pattern(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchValue(value=value):
            return _primitive_literal(value)
        case ast.MatchOr(patterns=patterns):
            return any(_literal_pattern(item) for item in patterns)
        case ast.MatchAs(pattern=inner) if inner is not None:
            return _literal_pattern(inner)
        case _:
            return False


def _pattern_literals(pattern: ast.pattern) -> tuple[ast.expr, ...]:
    match pattern:
        case ast.MatchValue(value=value) if _primitive_literal(value):
            return (value,)
        case ast.MatchOr(patterns=patterns):
            return tuple(node for item in patterns for node in _pattern_literals(item))
        case ast.MatchAs(pattern=inner) if inner is not None:
            return _pattern_literals(inner)
        case _:
            return ()


class _EnumResolution:
    def __init__(self, context: PythonFileContext, tree: ast.Module) -> None:
        self.context = context
        self.tree = tree
        self.local = NominalSource(context.path, context.source, tree)
        self.project: ProjectIndexSet | None = context.session.project
        self._modules: dict[Path, dict[str, NominalSource | None]] = {}
        self._classes: dict[NominalSource, dict[str, _Class]] = {}
        self._annotations: dict[NominalSource, AnnotationSemantics] = {}
        self._safe_members: dict[_Class, _SafeEnumMembers | None] = {}
        self._source_layout: _SourceLayout | None = None
        self._source_layout_failed = False

    def resolve_enum_operand(self, operand: ast.expr) -> _ResolvedEnum | None:
        via_value = False
        model = self._value_class(operand)
        if model is None and isinstance(operand, ast.Attribute) and operand.attr == "value":
            model = self._value_class(operand.value)
            via_value = True
        if model is None or _enum_kind(model) is None:
            return None
        return _ResolvedEnum(model=model, via_value=via_value)

    def build_fixes(
        self,
        usage_node: ast.expr | ast.pattern,
        resolved: _ResolvedEnum | None,
        literal_nodes: Sequence[ast.expr],
    ) -> tuple[Fix, ...]:
        if resolved is None or resolved.via_value or not literal_nodes or self.context.dynamic_namespace:
            return ()
        edits = self._resolved_fix_edits(usage_node, resolved.model, literal_nodes)
        if not edits:
            return ()
        return (
            Fix(
                f"Use named '{resolved.model.declaration.name}' enum member",
                AutofixPolicy.SAFE,
                python_source_hash(self.context.source),
                edits,
            ),
        )

    def _resolved_fix_edits(
        self, usage_node: ast.expr | ast.pattern, model: _Class, literal_nodes: Sequence[ast.expr]
    ) -> tuple[TextEdit, ...]:
        if (
            (members := self._safe_enum_members(model)) is None
            or (replacements := _resolve_literal_members(literal_nodes, members)) is None
            or (bound := self._bound_enum_expression(model, usage_node)) is None
            or (layout := self._layout()) is None
        ):
            return ()
        return _build_literal_edits(replacements, bound.expression, layout)

    def _safe_enum_members(self, model: _Class) -> _SafeEnumMembers | None:
        if model not in self._safe_members:
            self._safe_members[model] = _extract_safe_enum_members(model)
        return self._safe_members[model]

    def _layout(self) -> _SourceLayout | None:
        if self._source_layout is None and not self._source_layout_failed:
            self._source_layout = _build_source_layout(self.context.source)
            self._source_layout_failed = self._source_layout is None
        return self._source_layout

    def _bound_enum_expression(self, model: _Class, usage_node: ast.expr | ast.pattern) -> _BoundEnum | None:
        if model.source == self.local and (local_bound := self._local_class_binding(model, usage_node)) is not None:
            return local_bound
        if (direct := self._direct_import_binding(model, usage_node)) is not None:
            return direct
        return self._module_import_binding(model, usage_node)

    def _local_class_binding(self, model: _Class, usage_node: ast.expr | ast.pattern) -> _BoundEnum | None:
        declaration = model.declaration
        if declaration not in self.tree.body or (declaration.end_lineno or declaration.lineno) >= usage_node.lineno:
            return None
        name = declaration.name
        if (
            name in self.context.static_resource_provenance.mutated
            or name in self.context.binding_inventory.external_bindings
            or self.context.binding_inventory.bindings.get(self.tree, {}).get(name, ()) != (declaration,)
            or not _unshadowed_in_enclosing_scopes(name, self.tree, usage_node, self.context)
        ):
            return None
        return _BoundEnum(expression=name, root=name)

    def _direct_import_binding(self, model: _Class, usage_node: ast.expr | ast.pattern) -> _BoundEnum | None:
        for statement in self.tree.body:
            if (
                not isinstance(statement, ast.ImportFrom)
                or (statement.end_lineno or statement.lineno) >= usage_node.lineno
            ):
                continue
            for alias in statement.names:
                if alias.name == "*":
                    continue
                local_name = alias.asname or alias.name
                if not _valid_runtime_import_root(
                    local_name, statement, alias, tree=self.tree, usage_node=usage_node, context=self.context
                ):
                    continue
                if _same_class(self._resolve_import_from(statement, alias, ()), model):
                    return _BoundEnum(expression=local_name, root=local_name)
        return None

    def _module_import_binding(self, model: _Class, usage_node: ast.expr | ast.pattern) -> _BoundEnum | None:
        enum_name = model.declaration.name
        for statement in self.tree.body:
            if (statement.end_lineno or statement.lineno) >= usage_node.lineno:
                continue
            match statement:
                case ast.Import() if (
                    bound := self._module_binding_from_import(statement, model, enum_name, usage_node)
                ) is not None:
                    return bound
                case ast.ImportFrom() if (
                    bound := self._module_binding_from_import_from(statement, model, enum_name, usage_node)
                ) is not None:
                    return bound
                case _:
                    continue
        return None

    def _module_binding_from_import(
        self, statement: ast.Import, model: _Class, enum_name: str, usage_node: ast.expr | ast.pattern
    ) -> _BoundEnum | None:
        for alias in statement.names:
            root = alias.asname or alias.name.partition(".")[0]
            prefix = alias.asname or alias.name
            if not _valid_runtime_import_root(
                root, statement, alias, tree=self.tree, usage_node=usage_node, context=self.context
            ):
                continue
            qualified = f"{alias.name}.{enum_name}"
            resolved = self._imported_class(ast.Name(id=root, ctx=ast.Load()), self.local, qualified)
            expression = f"{prefix}.{enum_name}"
            if _same_class(resolved, model) and _is_dotted_identifier(expression):
                return _BoundEnum(expression=expression, root=root)
        return None

    def _module_binding_from_import_from(
        self, statement: ast.ImportFrom, model: _Class, enum_name: str, usage_node: ast.expr | ast.pattern
    ) -> _BoundEnum | None:
        for alias in statement.names:
            if alias.name == "*":
                continue
            local_name = alias.asname or alias.name
            if not _valid_runtime_import_root(
                local_name, statement, alias, tree=self.tree, usage_node=usage_node, context=self.context
            ):
                continue
            resolved = self._resolve_import_from(statement, alias, (enum_name,))
            expression = f"{local_name}.{enum_name}"
            if _same_class(resolved, model) and _is_dotted_identifier(expression):
                return _BoundEnum(expression=expression, root=local_name)
        return None

    def _resolve_import_from(
        self, statement: ast.ImportFrom, alias: ast.alias, suffix: tuple[str, ...]
    ) -> _Class | None:
        local_name = alias.asname or alias.name
        reference: ast.expr = ast.Name(id=local_name, ctx=ast.Load())
        for part in suffix:
            reference = ast.Attribute(value=reference, attr=part, ctx=ast.Load())
        if statement.level == 0 and statement.module is not None:
            qualified: str | None = ".".join((statement.module, alias.name, *suffix))
        else:
            qualified = None
        return self._imported_class(reference, self.local, qualified)

    def member_value_owner(self, member: ast.expr) -> str | None:
        if not isinstance(member, ast.Attribute):
            return None
        model = self._class_reference(member.value, self.local, member)
        if model is None or _enum_kind(model) not in _VALUE_COMPATIBLE_BASES:
            return None
        declaration = model.declaration
        return declaration.name if member.attr in class_enum_members(declaration) else None

    def python_operand(self, operand: ast.expr) -> bool:
        root = _root(operand)
        if root is None:
            return False
        match self._binding(root):
            case ast.arg():
                return True
            case ast.Name() as binding:
                match self.context.parents.get(binding):
                    case ast.For() | ast.AsyncFor() | ast.comprehension() | ast.AnnAssign():
                        return True
                    case ast.Assign(value=value):
                        return _primitive_literal(value)
                    case _:
                        return False
            case _:
                return False

    def _binding(self, name: ast.Name) -> ast.AST | None:
        scope = self.context.binding_inventory.scope(name)
        provenance = self.context.static_resource_provenance
        if isinstance(scope, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            return provenance.runtime_binding(name.id, name)
        return provenance.binding(name.id, name)

    def _value_class(self, operand: ast.expr, *, depth: int = 0) -> _Class | None:
        if depth >= _MAX_RESOLUTION_DEPTH:
            return None
        if isinstance(operand, ast.Name):
            binding = self._binding(operand)
            if isinstance(binding, ast.arg):
                return self._parameter_class(binding)
            statement = self.context.parents.get(binding) if binding is not None else None
            if isinstance(statement, ast.AnnAssign) and statement.lineno <= operand.lineno:
                return self._annotation_class(statement.annotation, self.local)
        if isinstance(operand, ast.Attribute):
            owner = self._value_class(operand.value, depth=depth + 1)
            if owner is not None and (field := _field_annotation(owner, operand.attr)) is not None:
                return self._annotation_class(field, owner.source)
        return None

    def _parameter_class(self, argument: ast.arg) -> _Class | None:
        parameters = self.context.parents.get(argument)
        if not isinstance(parameters, ast.arguments) or argument in {parameters.vararg, parameters.kwarg}:
            return None
        if argument.annotation is not None:
            return self._annotation_class(argument.annotation, self.local)
        function = self.context.parents.get(parameters)
        owner = self.context.parents.get(function) if function is not None else None
        if (
            isinstance(owner, ast.ClassDef)
            and function is not None
            and _instance_parameter(function, self.local) is argument
        ):
            return _Class(self.local, owner)
        return None

    def _annotation_class(self, annotation: ast.expr, source: NominalSource) -> _Class | None:
        tree = source.tree
        if tree is None:
            return None
        if source not in self._annotations:
            self._annotations[source] = (
                self.context.annotation_semantics if source is self.local else AnnotationSemantics.from_tree(tree)
            )
        semantics = self._annotations[source]
        members = [
            member
            for member in semantics.transparent_members(annotation)
            if not (isinstance(member, ast.Constant) and member.value is None)
        ]
        if len(members) != 1:
            return None
        return self._class_reference(members[0], source, annotation)

    def _class_reference(self, reference: ast.expr, source: NominalSource, anchor: ast.expr) -> _Class | None:
        root = _root(reference)
        if root is None:
            return None
        if source is self.local:
            provenance = self.context.static_resource_provenance
            binding = provenance.binding(root.id, anchor)
            if root.id in provenance.mutated:
                return None
            if isinstance(binding, ast.ClassDef) and isinstance(reference, ast.Name):
                return self._class(source, binding.name)
            if not isinstance(binding, ast.alias):
                return None
            qualified = import_name_for_binding(reference, binding, self.context.parents.get(binding))
        else:
            if isinstance(reference, ast.Name) and (declaration := self._class(source, reference.id)) is not None:
                return declaration
            qualified = source.imports.resolved_qualified_name(reference)
        return self._imported_class(reference, source, qualified)

    def _imported_class(self, reference: ast.expr, source: NominalSource, qualified: str | None) -> _Class | None:
        target_name = qualified or self._indexed_import(reference, source)
        for _ in range(_MAX_RESOLUTION_DEPTH):
            if target_name is None:
                return None
            module, _, name = target_name.rpartition(".")
            target = self._module(source.path, module)
            if target is None:
                return None
            if (declaration := self._class(target, name)) is not None:
                return declaration
            reference = ast.Name(id=name, ctx=ast.Load())
            target_name = target.imports.resolved_qualified_name(reference) or self._indexed_import(reference, target)
            source = target
        return None

    def _indexed_import(self, reference: ast.expr, source: NominalSource) -> str | None:
        if self.project is None or (unit := self.project.unit(source.path)) is None:
            return None
        suffix: list[str] = []
        while isinstance(reference, ast.Attribute):
            suffix.append(reference.attr)
            reference = reference.value
        if not isinstance(reference, ast.Name) or reference.id in source.imports.shadowed_names:
            return None
        symbol = unit.imports.get(reference.id)
        if symbol is None:
            return None
        return ".".join(filter(None, (symbol.module, symbol.name, *reversed(suffix))))

    def _module(self, origin: Path, module: str) -> NominalSource | None:
        modules = self._modules.setdefault(origin, {})
        if module not in modules:
            modules[module] = self._load_module(origin, module)
        return modules[module]

    def _load_module(self, origin: Path, module: str) -> NominalSource | None:
        unit = self.project.source_unit(module) if self.project is not None else None
        if unit is not None:
            return None if is_generated(unit.path, unit.source) else NominalSource(unit.path, unit.source, unit.tree)
        session = self.context.session
        path = session.local_source.resolve_module(origin, module, 0, facts=session.first_party)
        source = session.local_source.read_module(path) if path is not None else None
        if source is None or is_generated(source.path, source.source):
            return None
        return NominalSource(source.path, source.source, source.tree)

    def _class(self, source: NominalSource, name: str) -> _Class | None:
        if source not in self._classes:
            tree = source.tree
            self._classes[source] = _declared_classes(source, tree) if tree is not None else {}
        return self._classes[source].get(name)


def _declared_classes(source: NominalSource, tree: ast.Module) -> dict[str, _Class]:
    rebound = module_rebindings(tree)
    return {
        statement.name: _Class(source, statement)
        for statement in tree.body
        if isinstance(statement, ast.ClassDef) and statement.name not in rebound
    }


def _enum_kind(model: _Class) -> str | None:
    declaration = model.declaration
    if declaration.keywords:
        return None
    imports = model.source.imports
    for decorator in declaration.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if imports.resolved_qualified_name(target) not in {
            "enum.unique",
            "enum.verify",
            "typing.final",
            "typing_extensions.final",
        }:
            return None
    kind: str | None = None
    for base in declaration.bases:
        resolved = stdlib_enum_base(base, imports)
        if resolved in _ENUM_BASES and kind is None:
            kind = resolved
        elif not (
            isinstance(base, ast.Name) and base.id in _VALUE_LIKE_BASES and imports.builtin_is_unshadowed(base.id)
        ):
            return None
    if not {"__eq__", "__ne__"}.isdisjoint(scope_bound_names(declaration.body)):
        return None
    return kind


def _instance_parameter(node: ast.AST, source: NominalSource) -> ast.arg | None:
    if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) or not all(
        _is_safe_instance_decorator(decorator, source) for decorator in node.decorator_list
    ):
        return None
    parameters = node.args.posonlyargs + node.args.args
    return parameters[0] if parameters and parameters[0].arg == "self" else None


def _is_safe_instance_decorator(decorator: ast.expr, source: NominalSource) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    if isinstance(target, ast.Name) and target.id == "property" and source.imports.builtin_is_unshadowed("property"):
        return True
    return source.imports.resolved_qualified_name(target) in _SAFE_INSTANCE_DECORATORS


def _field_annotation(owner: _Class, name: str) -> ast.expr | None:
    declaration = owner.declaration
    annotations = [
        statement.annotation
        for statement in declaration.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
        and statement.target.id == name
    ]
    for method in declaration.body:
        if (
            not isinstance(method, ast.FunctionDef)
            or method.name != "__init__"
            or _instance_parameter(method, owner.source) is None
        ):
            continue
        annotations.extend(
            statement.annotation
            for statement in method.body
            if isinstance(statement, ast.AnnAssign)
            and isinstance(target := statement.target, ast.Attribute)
            and target.attr == name
            and isinstance(target.value, ast.Name)
            and target.value.id == "self"
        )
    return annotations[0] if len(annotations) == 1 else None


def _same_class(candidate: _Class | None, target: _Class) -> bool:
    return (
        candidate is not None
        and candidate.source == target.source
        and candidate.declaration.name == target.declaration.name
    )


def _is_dotted_identifier(expression: str) -> bool:
    parts = expression.split(".")
    return bool(parts) and all(part.isidentifier() for part in parts)


def _extract_safe_enum_members(model: _Class) -> _SafeEnumMembers | None:
    literal_type = _safe_enum_literal_type(model)
    tree = model.source.tree
    if literal_type is None or tree is None or model.declaration.name in written_attribute_roots(tree):
        return None
    value_to_member: dict[str | int, str] = {}
    seen_names: set[str] = set()
    for statement in model.declaration.body:
        if not _collect_enum_body_statement(statement, literal_type, seen_names, value_to_member):
            return None
    if not value_to_member:
        return None
    return _SafeEnumMembers(literal_type=literal_type, value_to_member=MappingProxyType(value_to_member))


def _safe_enum_literal_type(model: _Class) -> type[str | int] | None:
    if _enum_kind(model) is None:
        return None
    bases = model.declaration.bases
    imports = model.source.imports
    if len(bases) == 1:
        resolved = stdlib_enum_base(bases[0], imports)
        if resolved == "StrEnum":
            return str
        return int if resolved == "IntEnum" else None
    if len(bases) != _MIXIN_BASE_COUNT:
        return None
    first, second = bases
    if (
        not isinstance(first, ast.Name)
        or not imports.builtin_is_unshadowed(first.id)
        or (spec := _MIXIN_ENUM_SPECS.get(first.id)) is None
    ):
        return None
    return spec.literal_type if stdlib_enum_base(second, imports) in spec.bases else None


def _collect_enum_body_statement(
    statement: ast.stmt,
    literal_type: type[str | int],
    seen_names: set[str],
    value_to_member: dict[str | int, str],
) -> bool:
    match statement:
        case ast.Assign(targets=[ast.Name(id=name)], value=value) if not name.startswith("_"):
            literal = _literal_value(value)
            if literal is None or type(literal) is not literal_type or name in seen_names or literal in value_to_member:
                return False
            seen_names.add(name)
            value_to_member[literal] = name
            return True
        case ast.Expr(value=ast.Constant(value=str())) | ast.Pass() | ast.AnnAssign(target=ast.Name(), value=None):
            return True
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name):
            return not name.startswith("__") and name not in _FORBIDDEN_ENUM_METHODS
        case _:
            return False


def _resolve_literal_members(
    literal_nodes: Sequence[ast.expr], members: _SafeEnumMembers
) -> tuple[_LiteralReplacement, ...] | None:
    resolved: list[_LiteralReplacement] = []
    for node in literal_nodes:
        value = _literal_value(node)
        if value is None or type(value) is not members.literal_type:
            return None
        member_name = members.value_to_member.get(value)
        if member_name is None or node.end_lineno is None or node.end_col_offset is None:
            return None
        resolved.append(_LiteralReplacement(node=node, member_name=member_name))
    return tuple(resolved)


def _valid_runtime_import_root(
    root: str,
    statement: ast.Import | ast.ImportFrom,
    alias: ast.alias,
    *,
    tree: ast.Module,
    usage_node: ast.expr | ast.pattern,
    context: PythonFileContext,
) -> bool:
    if root in context.static_resource_provenance.mutated or root in context.binding_inventory.external_bindings:
        return False
    module_bindings = context.binding_inventory.bindings.get(tree, {}).get(root, ())
    if not module_bindings or not all(
        _compatible_import_binding(binding, statement, alias, root, context) for binding in module_bindings
    ):
        return False
    return _unshadowed_in_enclosing_scopes(root, tree, usage_node, context)


def _compatible_import_binding(
    binding: ast.AST,
    statement: ast.Import | ast.ImportFrom,
    alias: ast.alias,
    root: str,
    context: PythonFileContext,
) -> bool:
    if not isinstance(binding, ast.alias):
        return False
    match statement, context.parents.get(binding):
        case ast.Import(), ast.Import():
            if alias.asname is None and binding.asname is None:
                return binding.name.partition(".")[0] == root
            return binding.name == alias.name and binding.asname == alias.asname
        case ast.ImportFrom(), ast.ImportFrom() as parent:
            return (
                parent.module == statement.module
                and parent.level == statement.level
                and binding.name == alias.name
                and binding.asname == alias.asname
            )
        case _:
            return False


def _unshadowed_in_enclosing_scopes(
    root: str, tree: ast.Module, usage_node: ast.expr | ast.pattern, context: PythonFileContext
) -> bool:
    if root in _type_parameter_names(usage_node, context):
        return False
    bindings = context.binding_inventory.bindings
    scope = context.binding_inventory.scope(usage_node)
    while scope is not None and scope is not tree:
        if root in bindings.get(scope, {}):
            return False
        scope = context.binding_inventory.scope(scope)
    return scope is tree


def _type_parameter_names(node: ast.AST, context: PythonFileContext) -> frozenset[str]:
    names: set[str] = set()
    current: ast.AST | None = node
    while current is not None:
        if isinstance(current, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.TypeAlias):
            names.update(
                parameter.name
                for parameter in current.type_params
                if isinstance(parameter, ast.TypeVar | ast.ParamSpec | ast.TypeVarTuple)
            )
        current = context.parents.get(current)
    return frozenset(names)


def _build_source_layout(source: str) -> _SourceLayout | None:
    stripped = source.removeprefix("\ufeff")
    lines = tuple(StringIO(stripped, newline="").readlines())
    line_starts = [0]
    for line in lines:
        line_starts.append(line_starts[-1] + len(line))
    try:
        tokens = list(tokenize.generate_tokens(StringIO(stripped, newline="").readline))
    except tokenize.TokenError, IndentationError:
        return None
    comments: list[int] = []
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        line_number, char_col = token.start
        if line_number < 1 or line_number > len(lines):
            return None
        comments.append(line_starts[line_number - 1] + char_col)
    return _SourceLayout(lines=lines, line_starts=tuple(line_starts), comment_offsets=tuple(comments))


def _build_literal_edits(
    replacements: Sequence[_LiteralReplacement],
    bound_expression: str,
    layout: _SourceLayout,
) -> tuple[TextEdit, ...]:
    edits: list[TextEdit] = []
    for item in replacements:
        node = item.node
        end_lineno = node.end_lineno
        end_col_offset = node.end_col_offset
        if (
            end_lineno is None
            or end_col_offset is None
            or _comment_in_span(node.lineno, node.col_offset, end_lineno, end_col_offset, layout)
            or _adjacent_to_identifier(node.lineno, node.col_offset, end_lineno, end_col_offset, layout.lines)
        ):
            return ()
        edits.append(
            TextEdit(
                node.lineno,
                node.col_offset + 1,
                end_lineno,
                end_col_offset + 1,
                f"{bound_expression}.{item.member_name}",
            )
        )
    return tuple(edits)


def _comment_in_span(start_line: int, start_col: int, end_line: int, end_col: int, layout: _SourceLayout) -> bool:
    if start_line < 1 or end_line > len(layout.lines):
        return True
    start_offset = layout.line_starts[start_line - 1] + len(
        layout.lines[start_line - 1].encode("utf-8")[:start_col].decode("utf-8")
    )
    end_offset = layout.line_starts[end_line - 1] + len(
        layout.lines[end_line - 1].encode("utf-8")[:end_col].decode("utf-8")
    )
    return any(start_offset <= offset < end_offset for offset in layout.comment_offsets)


def _adjacent_to_identifier(start_line: int, start_col: int, end_line: int, end_col: int, lines: Sequence[str]) -> bool:
    if start_line < 1 or end_line > len(lines):
        return True
    before = lines[start_line - 1].encode("utf-8")[:start_col].decode("utf-8")
    after = lines[end_line - 1].encode("utf-8")[end_col:].decode("utf-8")
    if before and (before[-1].isalnum() or before[-1] == "_"):
        return True
    return bool(after) and (after[0].isalnum() or after[0] == "_")
