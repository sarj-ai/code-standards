from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import cached_property
from typing import TYPE_CHECKING, TypeGuard, final
from weakref import WeakKeyDictionary

from sarj_python_lint._analysis_session import AnalysisSession
from sarj_python_lint._file_context import PythonFileContext
from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins, annotation_reference
from sarj_python_lint.rules._ast_index import import_statements
from sarj_python_lint.rules._data_union_discriminator import record_required
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._nullable_outcome import nullable_annotation, nullable_outcome_field, record_fields
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit, SymbolRef
from sarj_python_lint.rules._pydantic_field_contract import MODEL_SOURCES, TYPING_SOURCES, model_namespace_hazards
from sarj_python_lint.rules._resource_provenance import import_name_for_binding


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet
    from pathlib import Path

    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._annotation_origins import ResolvedAnnotation

_MODEL_FIELDS = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_MODEL_CONFIGS = frozenset({"pydantic.ConfigDict", "pydantic.config.ConfigDict"})
_MODEL_BASES = frozenset(f"{module}.BaseModel" for module in MODEL_SOURCES)
_PASSIVE_CONFIG = frozenset({"frozen", "strict", "extra", "hide_input_in_errors"})
_PASSIVE_FIELDS = frozenset({"default", "description", "title", "examples", "repr"})
_REPLACE = frozenset({"copy.replace", "dataclasses.replace"})
_REPLACE_MODULES = frozenset(name.rpartition(".")[0] for name in _REPLACE)
_VALUE_CONTAINERS = frozenset({"list", "dict", "tuple", "set", "frozenset"})
_VALUE_TYPES = _VALUE_CONTAINERS | {"str", "int", "float", "bool", "bytes"}
_VALUE_CALLS = _VALUE_TYPES | {"len"}
_MODULE_BATCH_THRESHOLD = 8
_REPLACED_CACHE: WeakKeyDictionary[ProjectIndexSet, frozenset[SymbolRef]] = WeakKeyDictionary()


@dataclass(frozen=True, slots=True)
class _Domain:
    values: frozenset[str]
    enum: SymbolRef | None = None


@dataclass(frozen=True, slots=True)
class _Record:
    model: ast.ClassDef
    tags: Mapping[str, _Domain]
    payloads: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Producer:
    facts: AnnotationOrigins
    unit: SourceUnit
    keywords: Mapping[str, ast.expr]


@dataclass(frozen=True, slots=True)
class _GroupFinding:
    model: ast.ClassDef
    message: str
    severity: DiagnosticSeverity


@final
class ProducerCorrelations:
    def __init__(self, project: ProjectIndexSet, *, grouped: bool) -> None:
        self.project = project
        self.grouped = grouped
        self._session = AnalysisSession()
        self._session.project = project
        self._owned: dict[Path, tuple[_Record, ...]] = {}
        self._module_findings: dict[str, list[tuple[ast.ClassDef, str]]] = {}
        self._module_groups: dict[str, list[_GroupFinding]] = {}

    def diagnostics(self, context: PythonFileContext, code: str) -> list[Diagnostic]:
        unit = self.project.unit(context.path)
        if unit is None or unit.module is None or unit.source != context.source or not self._has_records(unit.module):
            return []
        entries = self._diagnostics_for_module(unit.module)
        return [
            Diagnostic(context.path, model.lineno, model.col_offset + 1, code, message, severity=Severity.ERROR)
            for model, message in entries
            if not context.suppressions.is_suppressed(model.lineno, code)
        ]

    def group_diagnostics(self, context: PythonFileContext, code: str) -> list[Diagnostic]:
        unit = self.project.unit(context.path)
        if unit is None or unit.module is None or unit.source != context.source or not self._has_records(unit.module):
            return []
        entries = self._groups_for_module(unit.module)
        return [
            Diagnostic(
                context.path,
                finding.model.lineno,
                finding.model.col_offset + 1,
                code,
                finding.message,
                severity=finding.severity,
            )
            for finding in entries
            if not context.suppressions.is_suppressed(finding.model.lineno, code)
        ]

    def _diagnostics_for_module(self, module: str) -> Sequence[tuple[ast.ClassDef, str]]:
        if "_findings" in self.__dict__:
            return self._findings.get(module, ())
        if (cached := self._module_findings.get(module)) is not None:
            return cached
        if len(self._module_findings) >= _MODULE_BATCH_THRESHOLD:
            return self._findings.get(module, ())
        records = self._module_records(module)
        produced = self._producers(frozenset(records))
        entries = [
            (records[symbol].model, message)
            for symbol, producers in produced.items()
            if (message := _message(records[symbol], producers)) is not None
        ]
        self._module_findings[module] = entries
        return entries

    def _groups_for_module(self, module: str) -> Sequence[_GroupFinding]:
        if "_groups" in self.__dict__:
            return self._groups.get(module, ())
        if (cached := self._module_groups.get(module)) is not None:
            return cached
        if len(self._module_groups) >= _MODULE_BATCH_THRESHOLD:
            return self._groups.get(module, ())
        records = self._module_records(module)
        produced = self._producers(frozenset(records))
        entries = [
            finding
            for symbol, producers in produced.items()
            for finding in self._groups_for_record(symbol, records[symbol], producers)
        ]
        self._module_groups[module] = entries
        return entries

    def _module_records(self, module: str) -> dict[SymbolRef, _Record]:
        if (unit := self.project.source_unit(module)) is None:
            return {}
        return {SymbolRef(module, record.model.name): record for record in self._owned_records(unit)}

    @cached_property
    def _produced(self) -> list[tuple[SymbolRef, _Record, list[_Producer]]]:
        records = self._records()
        return [
            (symbol, records[symbol], producers) for symbol, producers in self._producers(frozenset(records)).items()
        ]

    @cached_property
    def _findings(self) -> dict[str, list[tuple[ast.ClassDef, str]]]:
        findings: dict[str, list[tuple[ast.ClassDef, str]]] = {}
        for symbol, record, producers in self._produced:
            if (message := _message(record, producers)) is not None:
                findings.setdefault(symbol.module, []).append((record.model, message))
        return findings

    @cached_property
    def _groups(self) -> dict[str, list[_GroupFinding]]:
        findings: dict[str, list[_GroupFinding]] = {}
        for symbol, record, producers in self._produced:
            for finding in self._groups_for_record(symbol, record, producers):
                findings.setdefault(symbol.module, []).append(finding)
        return findings

    def _groups_for_record(
        self, symbol: SymbolRef, record: _Record, producers: Sequence[_Producer]
    ) -> Iterator[_GroupFinding]:
        for group in _guarded_groups(record, producers):
            yield _group_finding(record.model, group, Severity.ERROR)
        groups = _explicit_groups(record, producers)
        unit = self.project.source_unit(symbol.module)
        if not groups or unit is None:
            return
        facts = AnnotationOrigins(PythonFileContext(unit.path, unit.source, self._session))
        fields = record_fields(record.model, facts)
        if _has_annotation_metadata(fields, facts):
            return
        tags = self._tags(unit, fields, facts)
        if _message(_Record(record.model, tags, record.payloads), producers) is not None:
            return
        for presence, group in groups.items():
            if not any(_tag_dispatch(producers, tag, domain, presence) for tag, domain in tags.items()):
                yield _group_finding(record.model, group, Severity.WARNING)

    def _has_records(self, module: str) -> bool:
        unit = self.project.source_unit(module)
        return unit is not None and bool(self._owned_records(unit))

    def _records(self) -> dict[SymbolRef, _Record]:
        return {
            SymbolRef(unit.module, record.model.name): record
            for unit in self.project.source_units
            if unit.module is not None
            for record in self._owned_records(unit)
        }

    def _owned_records(self, unit: SourceUnit) -> tuple[_Record, ...]:
        if (owned := self._owned.get(unit.path)) is None:
            owned = self._owned[unit.path] = tuple(self._collect_owned(unit))
        return owned

    def _collect_owned(self, unit: SourceUnit) -> Iterator[_Record]:
        if is_test_path(unit.path) or is_test_support_path(unit.path) or unit.path.suffix != ".py":
            return
        if unit.module is None or self.project.source_unit(unit.module) is not unit or unit.tree is None:
            return
        context = PythonFileContext(unit.path, unit.source, self._session)
        if not context.generated:
            yield from self._unit_records(unit, context, unit.tree)

    def _unit_records(self, unit: SourceUnit, context: PythonFileContext, tree: ast.Module) -> Iterator[_Record]:
        if not any(marker in context.symbol_source for marker in ("BaseModel", "TypedDict", "dataclass")):
            return
        typed_dict_hint = "TypedDict" in unit.source
        models = [
            node for node in tree.body if _potential_record(node, typed_dict_hint=typed_dict_hint or self.grouped)
        ]
        if not models or model_namespace_hazards(context, escape_symbols=_MODEL_FIELDS | _MODEL_BASES):
            return
        facts = AnnotationOrigins(context)
        bindings = facts.provenance.bindings.get(tree, {})
        classes = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and bindings.get(node.name) == (node,)
            and node.name not in facts.provenance.mutated
            and node.name not in facts.provenance.external_bindings
        }
        for model in models:
            if (record := self._model_record(unit, model, facts, classes)) is not None:
                yield record

    def _model_record(
        self, unit: SourceUnit, model: ast.ClassDef, facts: AnnotationOrigins, classes: Mapping[str, ast.ClassDef]
    ) -> _Record | None:
        base = model.bases[0] if model.bases else None
        pydantic = base is not None and facts.qualified(base, base) in _MODEL_BASES
        required = True if pydantic else record_required(model, facts.context, facts.provenance, classes)
        if required is None or facts.provenance.bindings.get(unit.tree, {}).get(model.name) != (model,):
            return None
        pydantic = pydantic or (isinstance(base, ast.Name) and base.id in classes)
        fields = record_fields(model, facts)
        if (
            not _passive_record(model, facts, pydantic=pydantic)
            or nullable_outcome_field(model, fields, facts) is not None
        ):
            return None
        payloads = self._payloads(model, fields, facts, required=required)
        if self.grouped:
            return _Record(model, {}, payloads) if len(payloads) > 1 else None
        if not payloads:
            return None
        tags = self._tags(unit, fields, facts)
        return _Record(model, tags, payloads) if tags else None

    def _tags(
        self, unit: SourceUnit, fields: Mapping[str, ast.AnnAssign], facts: AnnotationOrigins
    ) -> dict[str, _Domain]:
        return {
            name: domain
            for name, field in fields.items()
            if (domain := self._domain(field.annotation, facts, unit)) is not None
        }

    def _payloads(
        self, model: ast.ClassDef, fields: Mapping[str, ast.AnnAssign], facts: AnnotationOrigins, *, required: bool
    ) -> tuple[str, ...]:
        if self.grouped:
            return tuple(
                name
                for name, field in fields.items()
                if nullable_annotation(field.annotation, facts) and not _is_none(field.annotation)
            )
        typed_dict = bool(model.bases) and facts.context.module_imports.resolves(
            model.bases[0], sources=TYPING_SOURCES, symbol="TypedDict"
        )
        return tuple(
            name
            for name, field in fields.items()
            if _nullable_payload(field, facts, required=required, typed_dict=typed_dict)
        )

    def _domain(self, annotation: ast.expr, facts: AnnotationOrigins, unit: SourceUnit) -> _Domain | None:
        resolved = facts.resolve_annotation(annotation)
        if resolved is None:
            return None
        node, at = resolved.expression, resolved.at
        if facts.builtin(node, "bool", at) or facts.qualified(node, at) == "builtins.bool":
            return _Domain(frozenset({"True", "False"}))
        if isinstance(node, ast.Subscript) and facts.qualified(node.value, at) in {
            "typing.Literal",
            "typing_extensions.Literal",
        }:
            return _literal_domain(node)
        symbol = _resolved_symbol(unit, node, facts, at=at)
        owner = self.project.source_unit(symbol.module) if symbol is not None else None
        if owner is None or owner.tree is None or symbol is None:
            return None
        enum_facts = (
            facts if owner is unit else AnnotationOrigins(PythonFileContext(owner.path, owner.source, self._session))
        )
        return _enum_domain(symbol, owner.tree, enum_facts)

    def _producers(self, records: frozenset[SymbolRef]) -> dict[SymbolRef, list[_Producer]]:
        if not records:
            return {}
        contexts: dict[Path, AnnotationOrigins] = {}
        calls: dict[SymbolRef, list[_Producer]] = {}
        blocked: set[SymbolRef] = set()
        for unit, reference, targets in self.project.class_references(records):
            if reference is None or (unit.module is not None and self.project.source_unit(unit.module) is not unit):
                blocked.update(targets)
                continue
            if unit.path not in contexts:
                contexts[unit.path] = AnnotationOrigins(PythonFileContext(unit.path, unit.source, self._session))
            facts = contexts[unit.path]
            context = facts.context
            parent = context.parents.get(reference)
            if (
                annotation_reference(reference, context)
                or _isinstance_reference(reference, parent, facts)
                or (isinstance(parent, ast.MatchClass) and parent.cls is reference)
            ):
                continue
            if (
                not isinstance(parent, ast.Call)
                or parent.func is not reference
                or (target := _resolved_symbol(unit, reference, facts)) is None
                or targets != {target}
                or (producer := _producer(parent, facts, unit)) is None
            ):
                blocked.update(targets)
            else:
                calls.setdefault(target, []).append(producer)
        return self._finalize_producers(calls, blocked)

    def _finalize_producers(
        self, calls: Mapping[SymbolRef, list[_Producer]], blocked: set[SymbolRef]
    ) -> dict[SymbolRef, list[_Producer]]:
        if not self.project.value_origins_complete or not (calls.keys() - blocked):
            return {}
        blocked.update(self._all_replaced_records())
        return {symbol: producers for symbol, producers in calls.items() if symbol not in blocked}

    def _all_replaced_records(self) -> frozenset[SymbolRef]:
        if (cached := _REPLACED_CACHE.get(self.project)) is None:
            cached = frozenset(self._replaced_records())
            _REPLACED_CACHE[self.project] = cached
        return cached

    def _replaced_records(self) -> Iterator[SymbolRef]:
        for unit in self.project.source_units:
            if is_test_path(unit.path) or is_test_support_path(unit.path):
                continue
            has_copy = self.project.unit_may_contain_all(unit, ("model_copy",)) or (
                self.project.unit_may_contain_all(unit, ("replace",))
                and self.project.unit_may_contain_any(unit, ("dataclasses", "copy"))
            )
            if not has_copy or unit.tree is None:
                continue
            context = PythonFileContext(unit.path, unit.source, self._session)
            if not (receivers := _replacement_receivers(context, unit.tree)):
                continue
            facts = AnnotationOrigins(context)
            contracts = DeclaredContracts(context)
            for receiver in receivers:
                if (symbol := _receiver_symbol(unit, receiver, facts, contracts)) is not None:
                    yield symbol


def _potential_record(node: ast.stmt, *, typed_dict_hint: bool) -> TypeGuard[ast.ClassDef]:
    return (
        isinstance(node, ast.ClassDef)
        and not node.type_params
        and (len(node.bases) == 1 or (not node.bases and bool(node.decorator_list)))
        and (
            typed_dict_hint
            or any(isinstance(field, ast.AnnAssign) and _admits_none(field.value) for field in node.body)
        )
    )


def _nullable_payload(field: ast.AnnAssign, facts: AnnotationOrigins, *, required: bool, typed_dict: bool) -> bool:
    if typed_dict:
        omitted = _omittable_key(field, facts, required=required)
    elif field.value is None:
        omitted = not _has_annotation_metadata({"": field}, facts)
    else:
        omitted = _admits_none(field.value)
    return omitted and not _is_none(field.annotation) and nullable_annotation(field.annotation, facts)


def _literal_domain(node: ast.Subscript) -> _Domain | None:
    literals = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
    values: set[str] = set()
    for literal in literals:
        if (value := _literal_tag(literal)) is None:
            return None
        values.add(value)
    return _Domain(frozenset(values)) if len(values) > 1 else None


def _resolved_symbol(
    unit: SourceUnit, expression: ast.expr, facts: AnnotationOrigins, *, at: ast.expr | None = None
) -> SymbolRef | None:
    if not isinstance(expression, ast.Name | ast.Attribute):
        return None
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    provenance = facts.provenance
    if (
        not isinstance(root, ast.Name)
        or root.id in provenance.mutated | provenance.external_bindings
        or provenance.wildcard
        or provenance.dynamic_namespace
    ):
        return None
    binding = provenance.runtime_binding(root.id, root) if at is None else facts.binding(root.id, at)
    if isinstance(binding, ast.ClassDef) and expression is root and provenance.scope(binding) is unit.tree:
        return ProjectIndexSet.resolve(unit, root)
    parent = facts.context.parents.get(binding) if binding is not None else None
    if isinstance(parent, ast.Import | ast.ImportFrom):
        return ProjectIndexSet.imported_symbol(unit, expression, parent)
    return None


def _enum_domain(symbol: SymbolRef, tree: ast.Module, facts: AnnotationOrigins) -> _Domain | None:
    provenance = facts.provenance
    if (
        provenance.wildcard
        or provenance.dynamic_namespace
        or symbol.name in provenance.mutated | provenance.external_bindings
    ):
        return None
    bindings = provenance.bindings.get(tree, {}).get(symbol.name, ())
    if len(bindings) != 1 or not isinstance(model := bindings[0], ast.ClassDef):
        return None
    if (
        model.keywords
        or model.decorator_list
        or len(model.bases) != 1
        or facts.qualified(model.bases[0], model.bases[0]) not in {"enum.Enum", "enum.StrEnum"}
    ):
        return None
    members: dict[str, str | int | bytes] = {}
    for statement in model.body:
        match statement:
            case ast.Expr(value=ast.Constant(value=str())):
                continue
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Constant(value=(str() | int() | bytes()) as value)):
                if name.startswith("_") or name in members or value in members.values():
                    return None
                members[name] = value
            case _:
                return None
    return _Domain(frozenset(members), symbol) if len(members) > 1 else None


def _passive_record(model: ast.ClassDef, facts: AnnotationOrigins, *, pydantic: bool) -> bool:
    if pydantic and (
        model.decorator_list
        or any(kw.arg not in _PASSIVE_CONFIG or not isinstance(kw.value, ast.Constant) for kw in model.keywords)
    ):
        return False
    return all(_passive_member(member, facts, pydantic=pydantic) for member in model.body) and all(
        not decorator.args
        and all(
            keyword.arg is not None
            and (keyword.arg != "init" or (isinstance(keyword.value, ast.Constant) and keyword.value.value is True))
            for keyword in decorator.keywords
        )
        for decorator in model.decorator_list
        if isinstance(decorator, ast.Call)
    )


def _passive_member(member: ast.stmt, facts: AnnotationOrigins, *, pydantic: bool) -> bool:
    match member:
        case (
            ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.Call() as value)
            | ast.Assign(targets=[ast.Name(id="model_config")], value=ast.Call() as value)
        ) if pydantic:
            return _plain_options(value, facts, _MODEL_CONFIGS, _PASSIVE_CONFIG)
        case ast.AnnAssign(target=ast.Name(), value=ast.Call() as value):
            return (
                _plain_options(value, facts, _MODEL_FIELDS, _PASSIVE_FIELDS, positional=True)
                if pydantic
                else _plain_options(value, facts, frozenset({"dataclasses.field"}), frozenset({"default", "repr"}))
            )
        case ast.FunctionDef(
            decorator_list=[decorator],
            args=ast.arguments(posonlyargs=posonly, args=args, vararg=None, kwonlyargs=[], kwarg=None, defaults=[]),
        ) if len(posonly) + len(args) == 1:
            return facts.builtin(decorator, "property", decorator) or (
                facts.qualified(decorator, decorator) == "builtins.property"
            )
        case (
            ast.AnnAssign(target=ast.Name(), value=ast.Constant() | ast.Tuple(elts=[]) | None)
            | ast.Pass()
            | ast.Expr(value=ast.Constant(value=str()))
        ):
            return True
        case _:
            return False


def _plain_options(
    value: ast.Call,
    facts: AnnotationOrigins,
    constructors: frozenset[str],
    options: frozenset[str],
    *,
    positional: bool = False,
) -> bool:
    return (
        facts.qualified(value.func, value) in constructors
        and len(value.args) <= int(positional)
        and all(isinstance(arg, ast.Constant) for arg in value.args)
        and all(keyword.arg in options and isinstance(keyword.value, ast.Constant) for keyword in value.keywords)
    )


def _omittable_key(field: ast.AnnAssign, facts: AnnotationOrigins, *, required: bool) -> bool:
    resolved = facts.resolve_annotation(field.annotation)
    if field.value is not None or resolved is None:
        return False
    outer, at = resolved.expression, resolved.at
    if isinstance(outer, ast.Subscript):
        wrapper = facts.qualified(outer.value, at)
        if wrapper in {"typing.NotRequired", "typing_extensions.NotRequired"}:
            return True
        if wrapper in {"typing.Required", "typing_extensions.Required"}:
            return False
    return not required


def _admits_none(default: ast.expr | None) -> bool:
    if isinstance(default, ast.Call):
        default = next((k.value for k in default.keywords if k.arg == "default"), next(iter(default.args), None))
    return default is None or (isinstance(default, ast.Constant) and default.value in {None, ...})


def _isinstance_reference(reference: ast.expr, parent: ast.AST | None, facts: AnnotationOrigins) -> bool:
    if isinstance(parent, ast.Tuple):
        reference, parent = parent, facts.context.parents.get(parent)
    match parent:
        case ast.Call(func=func, args=[_, classinfo], keywords=[]) if classinfo is reference:
            return facts.builtin(func, "isinstance", func) or facts.qualified(func, func) == "builtins.isinstance"
        case _:
            return False


def _producer(call: ast.Call, facts: AnnotationOrigins, unit: SourceUnit) -> _Producer | None:
    keywords = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    if call.args or len(keywords) != len(call.keywords):
        return None
    return _Producer(facts, unit, keywords)


def _replacement_receivers(context: PythonFileContext, tree: ast.Module) -> list[ast.expr]:
    names = _replacement_names(tree)
    if not names and "model_copy" not in context.symbol_source:
        return []
    return [
        receiver
        for call in context.nodes(ast.Call)
        if (receiver := _replacement_receiver(call, context, names)) is not None
    ]


def _replacement_names(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for statement in import_statements(tree):
        for binding in statement.names:
            local = binding.asname or binding.name.partition(".")[0]
            prefix = import_name_for_binding(ast.Name(id=local, ctx=ast.Load()), binding, statement)
            if prefix in _REPLACE:
                names.add(local)
            elif prefix in _REPLACE_MODULES:
                names.add(f"{local}.replace")
    return names


def _replacement_receiver(call: ast.Call, context: PythonFileContext, names: AbstractSet[str]) -> ast.expr | None:
    match call.func:
        case ast.Attribute(value=receiver, attr="model_copy"):
            return receiver if any(kw.arg in {"update", None} for kw in call.keywords) else None
        case ast.Name(id=local) if local in names:
            pass
        case ast.Attribute(value=ast.Name(id=local), attr="replace") if f"{local}.replace" in names:
            pass
        case _:
            return None
    if context.static_resource_provenance.runtime_import_name(call.func) in _REPLACE:
        return call.args[0] if call.args else next((kw.value for kw in call.keywords if kw.arg == "obj"), None)
    return None


def _receiver_symbol(
    unit: SourceUnit, receiver: ast.expr, facts: AnnotationOrigins, contracts: DeclaredContracts
) -> SymbolRef | None:
    if (model := contracts.value(receiver)) is not None and model.unit.module is not None:
        return SymbolRef(model.unit.module, model.declaration.name)
    value = receiver
    if isinstance(receiver, ast.Name):
        binding = facts.provenance.binding(receiver.id, receiver)
        parent = facts.context.parents.get(binding) if binding is not None else None
        declaration = binding if isinstance(binding, ast.arg) else parent
        if (
            isinstance(declaration, ast.arg | ast.AnnAssign)
            and declaration.annotation is not None
            and (annotation := facts.resolve_annotation(declaration.annotation)) is not None
        ):
            return _resolved_symbol(unit, annotation.expression, facts, at=annotation.at)
        if (constructor := facts.provenance.constructor(receiver, receiver)) is not None:
            value = constructor
    return _resolved_symbol(unit, value.func, facts) if isinstance(value, ast.Call) else None


def _is_none(value: ast.expr | None) -> bool:
    return isinstance(value, ast.Constant) and value.value is None


def _literal_tag(value: ast.expr) -> str | None:
    if isinstance(value, ast.Constant) and isinstance(value.value, str | int | bytes):
        return repr(value.value)
    if (
        isinstance(value, ast.UnaryOp)
        and isinstance(value.op, ast.USub)
        and isinstance(value.operand, ast.Constant)
        and type(value.operand.value) is int
    ):
        return repr(-value.operand.value)
    return None


def _guarded_groups(record: _Record, producers: Sequence[_Producer]) -> list[tuple[str, ...]]:
    groups: dict[tuple[str, ...], list[str]] = {}
    for payload in record.payloads:
        states = [_guard(producer.keywords.get(payload), producer.facts) for producer in producers]
        guards = tuple(state for state in states if state is not None)
        if len(guards) == len(states) and any(guard != "absent" for guard in guards):
            groups.setdefault(guards, []).append(payload)
    return [tuple(fields) for fields in groups.values() if len(fields) > 1]


def _guard(value: ast.expr | None, facts: AnnotationOrigins) -> str | None:
    match value:
        case None | ast.Constant(value=None):
            return "absent"
        case ast.IfExp(test=test, body=body, orelse=ast.Constant(value=None)) if _guard_value_present(
            body, test, facts, when_true=True
        ):
            return ast.dump(test)
        case ast.IfExp(test=test, body=ast.Constant(value=None), orelse=other) if _guard_value_present(
            other, test, facts, when_true=False
        ):
            return "not " + ast.dump(test)
        case _:
            return None


def _guard_value_present(value: ast.expr, guard: ast.expr, facts: AnnotationOrigins, *, when_true: bool) -> bool:
    if _explicit_presence(value, facts) is True or _guard_checks_present(guard, value, when_true=when_true):
        return True
    if (resolved := _guard_value_annotation(value, facts)) is None:
        return False
    origin, types = (
        (resolved.expression.value, _VALUE_CONTAINERS)
        if isinstance(resolved.expression, ast.Subscript)
        else (resolved.expression, _VALUE_TYPES)
    )
    return isinstance(origin, ast.Name) and origin.id in types and facts.builtin(origin, origin.id, resolved.at)


def _guard_checks_present(guard: ast.expr, value: ast.expr, *, when_true: bool) -> bool:
    if not isinstance(value, ast.Name):
        return False
    match guard:
        case (
            ast.Compare(left=ast.Name(id=name), ops=[op], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[op], comparators=[ast.Name(id=name)])
        ):
            present_op = ast.IsNot if when_true else ast.Is
            return name == value.id and isinstance(op, present_op)
        case _:
            return False


def _guard_value_annotation(value: ast.expr, facts: AnnotationOrigins) -> ResolvedAnnotation | None:
    match value:
        case ast.Name():
            annotation = _parameter_annotation(value, facts)
        case ast.Call(func=ast.Name(id=name)):
            definition = facts.binding(name, value)
            annotation = (
                definition.returns
                if isinstance(definition, ast.FunctionDef) and not definition.decorator_list
                else None
            )
        case ast.Subscript(value=ast.Name() as source, slice=position) if (index := _tuple_index(position)) is not None:
            return _tuple_item_annotation(source, index, facts)
        case _:
            return None
    return facts.resolve_annotation(annotation) if annotation is not None else None


def _parameter_annotation(value: ast.Name, facts: AnnotationOrigins) -> ast.expr | None:
    binding = facts.binding(value.id, value)
    return binding.annotation if isinstance(binding, ast.arg) else None


def _tuple_index(position: ast.expr) -> int | None:
    match position:
        case ast.Constant(value=int() as index) if type(index) is int:
            return index
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as index)) if type(index) is int:
            return -index
        case _:
            return None


def _tuple_item_annotation(value: ast.Name, index: int, facts: AnnotationOrigins) -> ResolvedAnnotation | None:
    annotation = _parameter_annotation(value, facts)
    if annotation is None or (resolved := facts.resolve_annotation(annotation)) is None:
        return None
    match resolved.expression:
        case ast.Subscript(value=origin, slice=element) if facts.builtin(origin, "tuple", resolved.at):
            items = element.elts if isinstance(element, ast.Tuple) else [element]
            item = _tuple_slot(items, index, resolved.at, facts)
            return facts.resolve_annotation(item, at=resolved.at) if item is not None else None
        case _:
            return None


def _tuple_slot(items: Sequence[ast.expr], index: int, at: ast.expr, facts: AnnotationOrigins) -> ast.expr | None:
    match items:
        case [item, ast.Constant(value=repeat)] if repeat is Ellipsis:
            return item
        case _ if -len(items) <= index < len(items):
            fixed_items = items[: index + 1] if index >= 0 else items[index:]
            if any(
                isinstance(item, ast.Starred)
                or (
                    isinstance(item, ast.Subscript)
                    and facts.qualified(item.value, at) in {"typing.Unpack", "typing_extensions.Unpack"}
                )
                for item in fixed_items
            ):
                return None
            return items[index]
        case _:
            return None


def _group_finding(model: ast.ClassDef, group: tuple[str, ...], severity: DiagnosticSeverity) -> _GroupFinding:
    fields = ", ".join(f"`{field}`" for field in group)
    if severity is Severity.WARNING:
        message = (
            f"Constructors of `{model.name}` always pass {fields} together or pass None for all of them. "
            "Hold them in one optional nested model so a partial set cannot be built."
        )
    else:
        message = (
            f"Every constructor of `{model.name}` sets {fields} together under one guard and "
            "leaves them None together otherwise; hold them in one optional nested model so a partial set cannot be built."
        )
    return _GroupFinding(model, message, severity)


def _explicit_groups(record: _Record, producers: Sequence[_Producer]) -> dict[tuple[bool, ...], tuple[str, ...]]:
    groups: dict[tuple[bool, ...], list[str]] = {}
    for payload in record.payloads:
        states = [_explicit_presence(producer.keywords.get(payload), producer.facts) for producer in producers]
        presence = tuple(state for state in states if state is not None)
        if len(presence) == len(states) and any(presence) and not all(presence):
            groups.setdefault(presence, []).append(payload)
    return {presence: tuple(fields) for presence, fields in groups.items() if len(fields) > 1}


def _explicit_presence(value: ast.expr | None, facts: AnnotationOrigins) -> bool | None:
    match value:
        case ast.Call(func=func, args=[ast.GeneratorExp(elt=ast.Constant(value=literal))], keywords=[]) if (
            type(literal) is int and literal == 1 and facts.builtin(func, "sum", func)
        ):
            return True
        case None:
            return None
        case _:
            return _present(value, facts, allow_opaque=False)


def _has_annotation_metadata(fields: Mapping[str, ast.AnnAssign], facts: AnnotationOrigins) -> bool:
    metadata: list[ast.expr] = []
    for field in fields.values():
        facts.context.annotation_semantics.transparent_members(field.annotation, annotated_metadata=metadata)
        if metadata:
            return True
    return False


def _tag_dispatch(producers: Sequence[_Producer], field: str, domain: _Domain, presence: Sequence[bool]) -> bool:
    present_tags: set[str] = set()
    absent_tags: set[str] = set()
    for producer, present in zip(producers, presence, strict=True):
        if (tag := _tag_value(producer, field, domain)) is None:
            return False
        (present_tags if present else absent_tags).add(tag)
    return present_tags.isdisjoint(absent_tags)


def _message(record: _Record, producers: Sequence[_Producer]) -> str | None:
    correlations: dict[str, str] = {}
    for tag, domain in record.tags.items():
        grouped = _grouped_producers(producers, tag, domain)
        values = domain.values if (enum := domain.enum) is None else {f"{enum.name}.{value}" for value in domain.values}
        allow_opaque = set(grouped) == values
        for payload in record.payloads:
            if present := _present_tags(grouped, payload, allow_opaque=allow_opaque):
                correlations.setdefault(payload, f"`{payload}` with `{tag}` in {{{', '.join(present)}}}")
    if not correlations:
        return None
    return (
        f"Constructors of `{record.model.name}` consistently supply {', '.join(correlations.values())} only. "
        "Consider a discriminated model union with required payloads in the matching variants."
    )


def _grouped_producers(producers: Sequence[_Producer], field: str, domain: _Domain) -> dict[str, list[_Producer]]:
    grouped: dict[str, list[_Producer]] = {}
    for producer in producers:
        if (tag := _tag_value(producer, field, domain)) is None:
            return {}
        grouped.setdefault(tag, []).append(producer)
    return grouped


def _present_tags(grouped: Mapping[str, list[_Producer]], payload: str, *, allow_opaque: bool) -> list[str]:
    present: list[str] = []
    for tag, producers in grouped.items():
        states = {
            _present(producer.keywords.get(payload), producer.facts, allow_opaque=allow_opaque)
            for producer in producers
        }
        if states == {True}:
            present.append(tag)
        elif states != {False}:
            return []
    return sorted(present) if len(present) < len(grouped) else []


def _tag_value(producer: _Producer, field: str, domain: _Domain) -> str | None:
    value = producer.keywords.get(field)
    if value is None:
        return None
    if domain.enum is None:
        literal = _literal_tag(value)
        return literal if literal in domain.values else None
    if (
        isinstance(value, ast.Attribute)
        and value.attr in domain.values
        and _resolved_symbol(producer.unit, value.value, producer.facts) == domain.enum
    ):
        return f"{domain.enum.name}.{value.attr}"
    return None


def _present(value: ast.expr | None, facts: AnnotationOrigins, *, allow_opaque: bool) -> bool | None:
    if value is None or _is_none(value):
        return False
    if isinstance(value, ast.IfExp) and (_is_none(value.body) or _is_none(value.orelse)):
        return None
    if (
        allow_opaque
        or isinstance(value, ast.Constant | ast.JoinedStr | ast.List | ast.Dict | ast.Tuple | ast.Set)
        or _literal_tag(value) is not None
    ):
        return True
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name):
        name = value.func.id
        if name in _VALUE_CALLS and facts.builtin(value.func, name, value.func):
            return True
    return None
