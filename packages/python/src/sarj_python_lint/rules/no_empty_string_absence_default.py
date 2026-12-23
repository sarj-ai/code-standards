from __future__ import annotations

import ast
from operator import itemgetter
from pathlib import Path
import re
from typing import TYPE_CHECKING, final, override

from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import MODEL_BASES, SETTINGS_BASES, DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules.no_nominal_rebrand import (
    _NominalBindings,  # pyright: ignore[reportPrivateUsage] -- Reuse the scoped annotation origin resolver.
)
from sarj_python_lint.rules.no_optional_nominal_rewrap import (
    _AnnotatedSources,  # pyright: ignore[reportPrivateUsage] -- Reuse first-party receiver and field resolution.
    _encloses,  # pyright: ignore[reportPrivateUsage] -- Find reads inside a comprehension's first iterable.
    _Reference,  # pyright: ignore[reportPrivateUsage] -- Carry the source of a mapping value annotation.
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit
    from sarj_python_lint.rules.no_optional_nominal_rewrap import (
        _Comprehension,  # pyright: ignore[reportPrivateUsage] -- Type the overridden row resolver.
        _Model,  # pyright: ignore[reportPrivateUsage] -- Type the result of the existing receiver resolver.
        _Source,  # pyright: ignore[reportPrivateUsage] -- Type the overridden value resolver.
    )


_MODEL_BASES = (
    MODEL_BASES | SETTINGS_BASES | {"pydantic.BaseSettings", "pydantic.v1.BaseModel", "pydantic.v1.BaseSettings"}
)
_FIELD_FUNCTIONS = frozenset(
    {
        "dataclasses.field",
        "pydantic.Field",
        "pydantic.fields.Field",
        "pydantic.v1.Field",
        "pydantic.v1.fields.Field",
    }
)
_DATACLASS_DECORATORS = frozenset({"dataclasses.dataclass", "pydantic.dataclasses.dataclass"})
_MAX_DEPTH = 12
_FULL_EVIDENCE_SCAN_THRESHOLD = 32
_EXAMPLE_PATH = "app/logto_provision.py"
_REJECT = """from pydantic import BaseModel


class GoogleProvisionSettings(BaseModel):
    client_id: str = ""
    client_secret: str = ""


def has_credentials(settings: GoogleProvisionSettings) -> bool:
    return bool(settings.client_id and settings.client_secret)
"""
_ACCEPT = """from pydantic import BaseModel


class GoogleCredentials(BaseModel):
    client_id: str
    client_secret: str


class ProvisionSettings(BaseModel):
    google: GoogleCredentials | None = None


def has_credentials(settings: ProvisionSettings) -> bool:
    return settings.google is not None
"""


class _ElementSources(_AnnotatedSources):
    def __init__(self, context: PythonFileContext, bindings: _NominalBindings) -> None:
        super().__init__(context, bindings)
        self.typed_list_rows = True

    @override
    def _value(self, expression: ast.expr, remaining: int, *, at: ast.expr | None = None) -> _Source | None:
        source = super()._value(expression, remaining, at=at)
        if (
            source is not None
            and isinstance(expression, ast.Subscript)
            and self._model(source.reference, remaining) is not None
        ):
            return None
        return source

    @override
    def _comprehension_row(self, scope: _Comprehension, expression: ast.Name, remaining: int) -> _Source | None:
        first, *later = scope.generators
        rebound = any(
            isinstance(node, ast.Name) and node.id == expression.id
            for generator in later
            for node in walk_ast(generator.target)
        )
        if rebound or _encloses(self.context, first.iter, expression):
            return None
        return super()._comprehension_row(scope, expression, remaining)


@final
class NoEmptyStringAbsenceDefault(ProjectRule):
    id = "no-empty-string-absence-default"
    code = "SARJ785"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use a nullable type for a string field whose empty default signals absence.",
        rationale="An empty string can pass through callers as a credential or URL even when it means unconfigured.",
        remediation=(
            "Use `str | None = None` or `NonEmptyStr | None = None` and test for None. "
            "Group fields configured together in a nullable model."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Requires a literal empty default on a built-in str field and a production truth test "
                "or comparison with an empty literal on a resolved reader."
            ),
            (
                "Only statically resolved first-party receivers are used. Limited tuple forwarding through a local "
                "literal and zip is followed. A string that treats empty as a meaningful value may still match."
            ),
        ),
        examples={
            "logto-empty-google-credentials": RuleExample(
                title="Empty strings stand in for missing Logto connector credentials",
                outcome=ExampleOutcome.MATCH,
                files={_EXAMPLE_PATH: _REJECT},
                focus_path=_EXAMPLE_PATH,
                expected_count=2,
                public=True,
            ),
            "logto-optional-google-credentials": RuleExample(
                title="A nullable credentials group represents the missing connector",
                outcome=ExampleOutcome.NO_MATCH,
                files={_EXAMPLE_PATH: _ACCEPT},
                focus_path=_EXAMPLE_PATH,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    def __init__(self) -> None:
        self._project_evidence: dict[ast.expr, str] | None = None
        self._scoped_project: ProjectIndexSet | None = None
        self._unit_contexts: dict[Path, PythonFileContext] = {}
        self._scoped_files: int = 0

    @override
    def prepare(self, indexes: ProjectIndexSet) -> None:
        super().prepare(indexes)
        self._project_evidence = None
        self._scoped_project = None
        self._unit_contexts.clear()
        self._scoped_files = 0

    def _evidence(self, context: PythonFileContext, fields: Sequence[tuple[ast.AnnAssign, str]]) -> dict[ast.expr, str]:
        if (project := self.project_indexes) is None:
            return _collect_evidence([context])
        if self._project_evidence is not None:
            return self._project_evidence
        if self._scoped_project is not project:
            self._scoped_project = project
            self._unit_contexts.clear()
            self._scoped_files = 0
        self._scoped_files += 1
        session = self._analysis_session or AnalysisSession()
        session.project = project
        if self._scoped_files > _FULL_EVIDENCE_SCAN_THRESHOLD:
            self._project_evidence = _collect_evidence(
                [
                    self._context_for_unit(unit, session)
                    for unit in project.source_units
                    if _production(unit.path) and not project.is_generated_unit(unit) and unit.tree is not None
                ]
            )
            return self._project_evidence
        return self._scoped_evidence(context, fields, project, session)

    def _context_for_unit(self, unit: SourceUnit, session: AnalysisSession) -> PythonFileContext:
        cached = self._unit_contexts.get(unit.path)
        if cached is None:
            cached = PythonFileContext(unit.path, unit.source, session)
            self._unit_contexts[unit.path] = cached
        return cached

    def _scoped_evidence(
        self,
        context: PythonFileContext,
        fields: Sequence[tuple[ast.AnnAssign, str]],
        project: ProjectIndexSet,
        session: AnalysisSession,
    ) -> dict[ast.expr, str]:
        candidates = {field.annotation: name for field, name in fields}
        names = frozenset(candidates.values())
        sorted_names = tuple(sorted(names))
        joined = "|".join(re.escape(name) for name in sorted_names)
        attr_re = re.compile(rf"\.\s*(?:{joined})\b")
        attr_bytes_re = (
            re.compile(rf"\.\s*(?:{joined})\b".encode("ascii")) if all(n.isascii() for n in sorted_names) else None
        )
        matching_units = sorted(
            (
                unit
                for unit in project.source_units
                if _production(unit.path)
                and project.unit_may_contain_any(unit, sorted_names)
                and (attr_bytes_re is None or project.unit_may_match_regex(unit, attr_bytes_re, attr_re))
                and not project.is_generated_unit(unit)
            ),
            key=lambda item: item.path,
        )
        evidence: dict[ast.expr, str] = {}
        for unit in matching_units:
            unit_ctx = context if unit.path == context.path else self._context_for_unit(unit, session)
            if unit_ctx.generated or not attr_re.search(unit_ctx.symbol_source):
                continue
            _record_evidence(unit_ctx, candidates, names, evidence)
            if len(evidence) == len(candidates):
                break
        return evidence

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or not _production(context.path) or context.generated:
            return []
        fields = _fields(context)
        if not fields:
            return []
        evidence = self._evidence(context, fields)
        return [
            self._diagnostic(context, field, name, location)
            for field, name in fields
            if (location := evidence.get(field.annotation)) is not None
            and not context.suppressions.is_suppressed(field.lineno, self.code)
        ]

    def _diagnostic(self, context: PythonFileContext, field: ast.AnnAssign, name: str, location: str) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=field.lineno,
            col=field.col_offset + 1,
            code=self.code,
            severity=Severity.ERROR,
            message=(
                f"`{name}` defaults to an empty string and is checked for absence at {location}. "
                "Use `str | None = None`, a nullable non-empty string, or a nullable settings group."
            ),
        )


def _production(path: Path) -> bool:
    return not is_test_path(path) and not is_test_support_path(path)


def _fields(context: PythonFileContext) -> list[tuple[ast.AnnAssign, str]]:
    if (tree := context.tree) is None or not ('""' in context.source or "''" in context.source):
        return []
    contracts = DeclaredContracts(context)
    origins = AnnotationOrigins(context)
    return [
        (field, field.target.id)
        for model in tree.body
        if isinstance(model, ast.ClassDef) and _field_owner(model, contracts, origins)
        for field in model.body
        if isinstance(field, ast.AnnAssign)
        and isinstance(field.target, ast.Name)
        and _empty_default(field.value, origins)
        and (annotation := context.annotation_semantics.parse(field.annotation)) is not None
        and (
            origins.builtin(annotation, "str", field.annotation)
            or origins.qualified(annotation, field.annotation) == "builtins.str"
        )
    ]


def _empty_default(value: ast.expr | None, origins: AnnotationOrigins) -> bool:
    return _empty(value) or (
        isinstance(value, ast.Call)
        and origins.qualified(value.func, value) in _FIELD_FUNCTIONS
        and (
            (len(value.args) == 1 and _empty(value.args[0]))
            or any(keyword.arg == "default" and _empty(keyword.value) for keyword in value.keywords)
        )
    )


def _field_owner(model: ast.ClassDef, contracts: DeclaredContracts, origins: AnnotationOrigins) -> bool:
    return (
        contracts.unit is not None and contracts.project.class_inherits_from(contracts.unit, model.name, _MODEL_BASES)
    ) or any(
        origins.qualified(decorator.func if isinstance(decorator, ast.Call) else decorator, model)
        in _DATACLASS_DECORATORS
        for decorator in model.decorator_list
    )


def _empty(expression: ast.expr | None) -> bool:
    match expression:
        case ast.Constant(value=str() as literal):
            return not literal
        case _:
            return False


def _collect_evidence(contexts: Sequence[PythonFileContext]) -> dict[ast.expr, str]:
    candidates = {
        field.annotation: name for context in contexts if not context.generated for field, name in _fields(context)
    }
    if not candidates:
        return {}
    names = frozenset(candidates.values())
    references = re.compile(r"\b(?:" + "|".join(re.escape(name) for name in sorted(names)) + r")\b")
    evidence: dict[ast.expr, str] = {}
    for context in sorted(contexts, key=lambda item: item.path):
        if references.search(context.source) and not context.generated:
            _record_evidence(context, candidates, names, evidence)
    return evidence


def _record_evidence(
    context: PythonFileContext, candidates: Mapping[ast.expr, str], names: frozenset[str], evidence: dict[ast.expr, str]
) -> None:
    if (tree := context.tree) is None:
        return
    bindings = _NominalBindings(context, tree)
    sources = _ElementSources(context, bindings)
    path = context.path
    if path.is_absolute() and path.is_relative_to(Path.cwd()):
        path = path.relative_to(Path.cwd())
    for read, line in sorted(_candidate_reads(context, bindings.origins, names), key=itemgetter(1)):
        annotation = _read_annotation(read, context, sources, bindings.origins)
        if annotation is not None and annotation in candidates:
            evidence.setdefault(annotation, f"{path}:{line}")


def _read_annotation(
    read: ast.Attribute, context: PythonFileContext, sources: _AnnotatedSources, origins: AnnotationOrigins
) -> ast.expr | None:
    receiver = sources._receiver(read.value, _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Reuse the scoped receiver resolver.
    if receiver is None:
        receiver = _mapping_value_receiver(read.value, context, sources)
    if receiver is None:
        receiver = _initializer_parameter_receiver(read.value, context, sources)
    if receiver is None:
        return _validator_self_annotation(read, context, origins)
    field = sources._field(receiver, read.attr, _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Match the exact field declaration.
    return field.expression if field is not None else None


def _validator_self_annotation(
    read: ast.Attribute, context: PythonFileContext, origins: AnnotationOrigins
) -> ast.expr | None:
    receiver = read.value
    if not isinstance(receiver, ast.Name) or receiver.id != "self":
        return None
    provenance = context.static_resource_provenance
    method = provenance.scope(receiver)
    if not isinstance(method, ast.FunctionDef):
        return None
    positional = (*method.args.posonlyargs, *method.args.args)
    owner = context.parents.get(method)
    if (
        not isinstance(owner, ast.ClassDef)
        or not positional
        or provenance.binding(receiver.id, receiver) is not positional[0]
        or len(method.decorator_list) != 1
        or not _after_model_validator(method.decorator_list[0], origins)
    ):
        return None
    members = provenance.bindings.get(owner, {}).get(read.attr, ())
    if len(members) == 1 and isinstance(field := context.parents.get(members[0]), ast.AnnAssign):
        return field.annotation
    return None


def _after_model_validator(decorator: ast.expr, origins: AnnotationOrigins) -> bool:
    match decorator:
        case ast.Call(func=function, args=[], keywords=[ast.keyword(arg="mode", value=ast.Constant(value="after"))]):
            return origins.qualified(function, decorator) in {
                "pydantic.model_validator",
                "pydantic.functional_validators.model_validator",
            }
        case _:
            return False


def _candidate_reads(
    context: PythonFileContext, origins: AnnotationOrigins, names: frozenset[str]
) -> Iterator[tuple[ast.Attribute, int]]:
    for read in context.nodes(ast.Attribute):
        if read.attr in names and isinstance(read.ctx, ast.Load) and _checks_empty(read, context, origins):
            yield read, read.lineno
    for generator in context.nodes(ast.comprehension):
        yield from _zipped_checks(generator, context, origins, names)


def _mapping_value_receiver(
    receiver: ast.expr, context: PythonFileContext, sources: _AnnotatedSources
) -> _Model | None:
    if not isinstance(receiver, ast.Name) or (loop := _items_loop(receiver, context, value=True)) is None:
        return None
    value = sources._value(loop, _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Resolve the mapping's declared type.
    if value is None:
        return None
    owner, annotation, at = value.reference
    match owner.annotation_semantics.parse(annotation):
        case ast.Subscript(value=ast.Name(id="dict"), slice=ast.Tuple(elts=[_, member])) if (
            owner.module_imports.builtin_is_unshadowed("dict")
        ):
            return sources._model(_Reference(owner, member, at or annotation), _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Resolve the collection member in its defining module.
        case _:
            return None


def _initializer_parameter_receiver(
    receiver: ast.expr, context: PythonFileContext, sources: _AnnotatedSources
) -> _Model | None:
    match receiver:
        case ast.Attribute(value=ast.Name() as instance, attr=attribute):
            pass
        case _:
            return None
    owner = sources._receiver(instance, _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Resolve the method's own class.
    if owner is None or owner.owner is not context:
        return None
    match context.static_resource_provenance.bindings.get(owner.declaration, {}).get("__init__", ()):
        case [ast.FunctionDef(decorator_list=[]) as initializer]:
            pass
        case _:
            return None
    stores = [
        node
        for node in walk_ast(owner.declaration)
        if isinstance(node, ast.Attribute)
        and node.attr == attribute
        and isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name)
    ]
    positional = (*initializer.args.posonlyargs, *initializer.args.args)
    match stores:
        case [ast.Attribute(value=ast.Name(id=self_name)) as store] if positional and self_name == positional[0].arg:
            pass
        case _:
            return None
    match context.parents.get(store):
        case ast.Assign(targets=[target], value=ast.Name() as value) as statement if (
            target is store and statement in initializer.body
        ):
            pass
        case _:
            return None
    binding = context.static_resource_provenance.runtime_binding(value.id, value)
    parameters = (*positional[1:], *initializer.args.kwonlyargs)
    if not isinstance(binding, ast.arg) or binding not in parameters or binding.annotation is None:
        return None
    return sources._model(_Reference(context, binding.annotation), _MAX_DEPTH)  # ruff: ignore[private-member-access] # pyright: ignore[reportPrivateUsage] -- Resolve the parameter's declared model.


def _items_loop(read: ast.Name, context: PythonFileContext, *, value: bool) -> ast.expr | None:
    binding = context.static_resource_provenance.binding(read.id, read)
    match context.parents.get(binding) if binding is not None else None:
        case ast.Tuple(elts=[key, item]) as target if (item if value else key) is binding:
            match context.parents.get(target):
                case ast.For(
                    target=assigned, iter=ast.Call(func=ast.Attribute(value=table, attr="items"), args=[], keywords=[])
                ) if assigned is target:
                    return table
                case _:
                    return None
        case _:
            return None


def _zipped_checks(
    generator: ast.comprehension, context: PythonFileContext, origins: AnnotationOrigins, names: frozenset[str]
) -> Iterator[tuple[ast.Attribute, int]]:
    match generator:
        case ast.comprehension(
            target=ast.Tuple(elts=[ast.Name(), ast.Name() as value]),
            iter=ast.Call(
                func=function,
                args=[ast.Name() as labels, ast.Subscript(value=ast.Name() as table, slice=ast.Name() as key)],
                keywords=[ast.keyword(arg="strict", value=ast.Constant(value=True))],
            ),
        ) if origins.builtin(function, "zip", function):
            pass
        case _:
            return
    for check in generator.ifs:
        if isinstance(check, ast.Name) and context.static_resource_provenance.binding(check.id, check) is value:
            for item in _zipped_fields(table, key, labels, context):
                if item.attr in names:
                    yield item, check.lineno


def _zipped_fields(
    table: ast.Name, key: ast.Name, labels: ast.Name, context: PythonFileContext
) -> Iterator[ast.Attribute]:
    origin = _items_loop(key, context, value=False)
    if not isinstance(origin, ast.Name) or _items_loop(labels, context, value=True) is not origin:
        return
    keys = _literal_dict(origin, context)
    values = _literal_dict(table, context, only_read=True)
    if keys is None or values is None or values.keys() != keys.keys():
        return
    for name, label_row in keys.items():
        row = values[name]
        if isinstance(label_row, ast.Tuple) and isinstance(row, ast.Tuple) and len(row.elts) == len(label_row.elts):
            yield from (item for item in row.elts if isinstance(item, ast.Attribute))


def _literal_dict(read: ast.Name, context: PythonFileContext, *, only_read: bool = False) -> dict[str, ast.expr] | None:
    provenance = context.static_resource_provenance
    binding = provenance.binding(read.id, read)
    if not isinstance(binding, ast.Name) or (only_read and provenance.binding_reads(read.id, binding) != [read]):
        return None
    value = provenance.assignment_value(binding, read)
    if not isinstance(value, ast.Dict):
        return None
    entries = {
        key.value: item
        for key, item in zip(value.keys, value.values, strict=True)
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    }
    return entries if len(entries) == len(value.keys) else None


def _checks_empty(read: ast.Attribute, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    parent = context.parents.get(read)
    match parent:
        case ast.Call(func=callee, args=[target], keywords=[]) as len_call if target is read and origins.builtin(
            callee, "len", len_call
        ):
            return _checks_zero_length(len_call, context, origins)
        case ast.Compare():
            return _compares_with_empty(read, parent)
        case _:
            return _truth_test(read, context, origins)


def _checks_zero_length(len_call: ast.Call, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    parent = context.parents.get(len_call)
    if isinstance(parent, ast.Compare):
        return _compares_with_zero(len_call, parent)
    return _truth_test(len_call, context, origins)


def _compares_with_zero(expression: ast.expr, comparison: ast.Compare) -> bool:
    operands = [comparison.left, *comparison.comparators]
    return any(
        isinstance(operator, ast.Eq | ast.NotEq | ast.Lt | ast.LtE | ast.Gt | ast.GtE)
        and ((left is expression and _is_zero(right)) or (right is expression and _is_zero(left)))
        for left, operator, right in zip(operands[:-1], comparison.ops, operands[1:], strict=True)
    )


def _is_zero(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and type(node.value) is int and node.value == 0


def _compares_with_empty(read: ast.expr, comparison: ast.Compare) -> bool:
    operands = [comparison.left, *comparison.comparators]
    return any(
        isinstance(operator, ast.Eq | ast.NotEq | ast.Lt | ast.LtE | ast.Gt | ast.GtE)
        and ((left is read and _empty(right)) or (right is read and _empty(left)))
        for left, operator, right in zip(operands[:-1], comparison.ops, operands[1:], strict=True)
    )


def _truth_test(expression: ast.expr, context: PythonFileContext, origins: AnnotationOrigins) -> bool:
    match context.parents.get(expression):
        case ast.If(test=test) | ast.IfExp(test=test) | ast.While(test=test) | ast.Assert(test=test):
            return test is expression
        case ast.UnaryOp(op=ast.Not(), operand=operand):
            return operand is expression
        case ast.BoolOp(values=values) as operation:
            return values[-1] is not expression or _truth_test(operation, context, origins)
        case ast.Call(args=[operand], keywords=[]) as call:
            return operand is expression and origins.builtin(call.func, "bool", call)
        case ast.comprehension(ifs=guards):
            return expression in guards
        case ast.match_case(guard=guard):
            return guard is expression
        case _:
            return False
