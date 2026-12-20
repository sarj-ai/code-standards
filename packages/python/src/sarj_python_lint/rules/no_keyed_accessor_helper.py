from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
import sys
from typing import TYPE_CHECKING, ClassVar, Final, final, override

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
from sarj_python_lint.rules._mapping_shape_reads import MappingRead
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._test_composition import direct_nodes
from sarj_python_lint.rules.require_pydantic_for_mapping_shape import MappingShapeFacts


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint.rules._project_index import SourceUnit
    from sarj_python_lint.rules._test_composition import Function


_MIN_FIELDS = 2
_MAX_FIELDS = 8
_TYPE_PREDICATES = frozenset(
    {"typing.TypeGuard", "typing.TypeIs", "typing_extensions.TypeGuard", "typing_extensions.TypeIs"}
)
_FIELD_TYPES: Final[Mapping[str, str]] = {
    "bool": "StrictBool",
    "int": "StrictInt",
    "str": "StrictStr",
    "dict": "a nested model",
}
_PLAIN_TYPES: Final[Mapping[str, str]] = {
    "NonEmptyStr": "str",
    "StrictBool": "bool",
    "StrictInt": "int",
    "StrictStr": "str",
    "a nested model": "a nested dataclass",
}
_BAD = """type JsonValue = str | list[JsonValue] | dict[str, JsonValue] | None


def _string(entry: dict[str, JsonValue], key: str) -> str:
    value = entry.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"Selected environment requires {key}")
    return value


def platform_entry(entry: dict[str, JsonValue]) -> tuple[str, str, str]:
    return _string(entry, "project"), _string(entry, "workspace"), _string(entry, "tfvars_secret")
"""
_GOOD = """from typing import Annotated

from pydantic import BaseModel, StringConstraints


type NonEmptyStr = Annotated[str, StringConstraints(min_length=1, strict=True)]


class PlatformEntry(BaseModel):
    project: NonEmptyStr
    workspace: NonEmptyStr
    tfvars_secret: NonEmptyStr


def platform_entry(entry: object) -> PlatformEntry:
    return PlatformEntry.model_validate(entry)
"""


@dataclass(frozen=True, slots=True)
class _Accessor:
    mapping: ast.arg
    key: ast.arg
    field_type: str
    default: ast.expr | None


@dataclass(frozen=True, slots=True)
class _CallGroup:
    context: PythonFileContext
    caller: Function | None
    mapping: ast.AST | str


@final
class NoKeyedAccessorHelper(ProjectRule):
    id = "no-keyed-accessor-helper"
    code = "SARJ794"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare the record a keyed accessor helper validates field by field.",
        rationale=(
            "Keyed helpers that test an open mapping's value repeat the same parsing at every use. "
            "Literal-key calls make the required record shape visible across multiple call sites."
        ),
        remediation=(
            "Declare a Pydantic model with the fields the call sites name, using checked scalar types, "
            "defaults and aliases as needed. Validate the mapping once. A standalone script that imports only "
            "the standard library can instead declare a frozen dataclass and parse the raw mapping into it once."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks undecorated functions with an open mapping and a str key parameter. The keyed value must "
                "be used in a type or truth test. At least two distinct literal keys must appear at resolved calls."
            ),
            (
                "Call sites are resolved within the module and through stable first-party imports when the project "
                "index is available. Methods, variadic signatures, test callers, and computed-only keys are excluded."
            ),
            (
                "A diagnostic is emitted at the helper definition. Field hints use up to eight keys from the "
                "largest caller and mapping group and are advisory. Preserve defaults and rejection behavior."
            ),
        ),
        examples={
            "keyed-environment-accessor": RuleExample(
                scenario="environment-record",
                title="A computed-key helper validates named environment fields",
                outcome=ExampleOutcome.MATCH,
                files={"scripts/sarj_ops.py": _BAD},
                focus_path="scripts/sarj_ops.py",
                expected_count=1,
                public=True,
            ),
            "validated-environment-record": RuleExample(
                scenario="environment-record",
                title="A named model validates the environment at the boundary",
                outcome=ExampleOutcome.NO_MATCH,
                files={"scripts/sarj_ops.py": _GOOD},
                focus_path="scripts/sarj_ops.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = "Declare the record a keyed accessor helper validates field by field."

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or not {"vendor", "vendored", "third_party"}.isdisjoint(context.path.parts)
        ):
            return []
        if "str" not in context.symbol_source:
            return []
        facts = MappingShapeFacts(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if context.suppressions.is_suppressed(function.lineno, self.code) or facts.raw_boundary(function):
                continue
            if (accessor := _accessor(function, facts)) is not None and (
                message := _field_message(function, accessor, facts)
            ) is not None:
                findings.append(
                    Diagnostic(
                        context.path,
                        function.lineno,
                        function.col_offset + 1,
                        self.code,
                        message,
                        severity=Severity.ERROR,
                    )
                )
        return findings


def _accessor(function: Function, facts: MappingShapeFacts) -> _Accessor | None:
    if function.decorator_list or function.args.vararg or function.args.kwarg:
        return None
    if isinstance(facts.context.parents.get(function), ast.ClassDef):
        return None
    parameters = [*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs]
    annotated = [parameter for parameter in parameters if parameter.annotation is not None]
    if len(annotated) < _MIN_FIELDS:
        return None
    body = tuple(direct_nodes(function))
    for node in body:
        if (selection := _selection(node, parameters, facts)) is None:
            continue
        mapping, key = selection
        if not _only_field_keys(key, mapping, facts) or (kind := _tested_type(node, function, body, facts)) is None:
            continue
        match node:
            case ast.Call(args=[_, default]):
                return _Accessor(mapping, key, kind, default)
            case _:
                return _Accessor(mapping, key, kind, None)
    return None


def _selection(
    node: ast.AST, parameters: Sequence[ast.arg], facts: MappingShapeFacts
) -> tuple[ast.arg, ast.arg] | None:
    if not isinstance(node, ast.expr) or (read := MappingRead.of(node)) is None:
        return None
    if not isinstance(read.receiver, ast.Name) or not isinstance(read.key, ast.Name):
        return None
    mapping = facts.binding(read.receiver.id, read.receiver)
    key = facts.binding(read.key.id, read.key)
    if (
        not isinstance(mapping, ast.arg)
        or not isinstance(key, ast.arg)
        or mapping not in parameters
        or key not in parameters
    ):
        return None
    if mapping.annotation is None or key.annotation is None:
        return None
    if (key_type := facts.semantics.parse(key.annotation)) is None or not facts.builtin(
        key_type, "str", key.annotation
    ):
        return None
    if not (
        facts.annotation(mapping.annotation, mapping.annotation, mapping=True)
        or facts.annotation(mapping.annotation, mapping.annotation, mapping=False)
    ):
        return None
    return mapping, key


def _only_field_keys(key: ast.arg, mapping: ast.arg, facts: MappingShapeFacts) -> bool:
    return all(_field_key_use(read, mapping, facts) for read in facts.provenance.binding_reads(key.arg, key))


def _field_key_use(read: ast.Name, mapping: ast.arg, facts: MappingShapeFacts) -> bool:
    match facts.context.parents.get(read):
        case ast.FormattedValue(value=value) if value is read:
            return True
        case ast.Subscript(value=ast.Name() as receiver, slice=key) if key is read:
            pass
        case ast.Call(func=ast.Attribute(value=ast.Name() as receiver, attr="get"), args=[key, *_]) if key is read:
            pass
        case ast.Compare(left=key, ops=[ast.In() | ast.NotIn()], comparators=[ast.Name() as receiver]) if key is read:
            pass
        case _:
            return False
    return facts.binding(receiver.id, receiver) is mapping


def _tested_type(read: ast.AST, function: Function, body: tuple[ast.AST, ...], facts: MappingShapeFacts) -> str | None:
    uses: set[ast.AST] = {read}
    match facts.context.parents.get(read):
        case ast.Assign(targets=[ast.Name() as local]):
            uses.update(facts.provenance.binding_reads(local.id, local))
        case ast.AnnAssign(target=ast.Name() as local):
            uses.update(facts.provenance.binding_reads(local.id, local))
        case _:
            pass
    kinds = {_type_test(node, uses, facts) for node in body}
    if "NonEmptyStr" in kinds or {"str", "truth"} <= kinds:
        return "NonEmptyStr"
    for name, label in _FIELD_TYPES.items():
        if name in kinds:
            return label
    if not kinds.difference({None}):
        return None
    return ast.unparse(function.returns) if function.returns is not None else "a precise type"


def _type_test(node: ast.AST, uses: AbstractSet[ast.AST], facts: MappingShapeFacts) -> str | None:
    match node:
        case ast.UnaryOp(op=ast.Not(), operand=value) if value in uses:
            return "truth"
        case ast.If(test=value) | ast.IfExp(test=value) | ast.While(test=value) if value in uses:
            return "truth"
        case ast.Match(subject=value, cases=cases) if value in uses:
            return _matched_type(cases, facts)
        case ast.Compare(
            left=ast.Call(func=func, args=[value], keywords=[]), ops=[ast.Is() | ast.IsNot()], comparators=[rhs]
        ) if value in uses and facts.builtin(func, "type", func):
            return _builtin_kind(rhs, facts)
        case ast.Call(func=func, args=[value, checked], keywords=[]) if value in uses and facts.builtin(
            func, "isinstance", func
        ):
            return _builtin_kind(checked, facts)
        case ast.Call(func=ast.Name() as func, args=[value], keywords=[]) if value in uses:
            return _guarded_kind(func, facts)
        case _:
            return None


def _guarded_kind(func: ast.Name, facts: MappingShapeFacts) -> str | None:
    match facts.binding(func.id, func):
        case ast.FunctionDef(returns=ast.Subscript(value=origin, slice=target)) as guard if (
            not guard.decorator_list and facts.qualified(origin, origin) in _TYPE_PREDICATES
        ):
            container = target.value if isinstance(target, ast.Subscript) else target
            return _builtin_kind(container, facts)
        case _:
            return None


def _builtin_kind(node: ast.expr, facts: MappingShapeFacts) -> str:
    if isinstance(node, ast.Name) and node.id in _FIELD_TYPES and facts.builtin(node, node.id, node):
        return node.id
    return "type test"


def _matched_type(cases: Sequence[ast.match_case], facts: MappingShapeFacts) -> str | None:
    for case in cases:
        if isinstance(pattern := case.pattern, ast.MatchClass):
            kind = _builtin_kind(pattern.cls, facts)
            if (
                kind == "str"
                and isinstance(case.guard, ast.Name)
                and any(isinstance(member, ast.MatchAs) and member.name == case.guard.id for member in pattern.patterns)
            ):
                return "NonEmptyStr"
            return kind
    return None


def _field_message(function: Function, accessor: _Accessor, facts: MappingShapeFacts) -> str | None:
    groups: defaultdict[_CallGroup, dict[str, str]] = defaultdict(dict)
    distinct: set[str] = set()
    returned_records: set[_CallGroup] = set()
    for call, caller_facts in _calls(function, facts):
        arguments = _call_arguments(call, function)
        value, key = arguments.get(accessor.mapping.arg), arguments.get(accessor.key.arg)
        if value is None or not isinstance(key, ast.Constant) or not isinstance(key.value, str):
            continue
        distinct.add(key.value)
        group = _group(value, call, caller_facts)
        groups[group].setdefault(key.value, _field_description(accessor, arguments, function))
        if _in_returned_dictionary(call, caller_facts.context):
            returned_records.add(group)
    if len(distinct) < _MIN_FIELDS or not groups:
        return None
    group, fields = max(groups.items(), key=lambda item: len(item[1]))
    label = _group_name(group, returned_record=group in returned_records)
    script = _standard_library_script(facts.context)
    rendered = ", ".join(
        f"{name}: {_plain_hint(hint) if script else hint}" for name, hint in list(fields.items())[:_MAX_FIELDS]
    )
    rest = f" (+{len(fields) - _MAX_FIELDS} more)" if len(fields) > _MAX_FIELDS else ""
    advice = (
        "Declare a frozen dataclass and parse the raw mapping into it once"
        if script
        else "Declare a Pydantic model and validate once"
    )
    return (
        f"Accessor helper `{function.name}` validates one field at a time. Its call sites read {len(distinct)} fixed keys. "
        f"{advice}, for example `{label}` with {rendered}{rest}."
    )


def _standard_library_script(context: PythonFileContext) -> bool:
    if context.tree is None or not (context.source.startswith("#!") or "scripts" in context.path.parts[:-1]):
        return False
    return all(
        node.level == 0 and node.module is not None and node.module.partition(".")[0] in sys.stdlib_module_names
        if isinstance(node, ast.ImportFrom)
        else all(alias.name.partition(".")[0] in sys.stdlib_module_names for alias in node.names)
        for node in context.nodes(ast.Import, ast.ImportFrom)
    )


def _plain_hint(hint: str) -> str:
    kind, separator, default = hint.partition(" = ")
    return f"{_PLAIN_TYPES.get(kind, kind)}{separator}{default}"


def _calls(function: Function, facts: MappingShapeFacts) -> Iterator[tuple[ast.Call, MappingShapeFacts]]:
    for call in facts.context.nodes(ast.Call):
        if isinstance(call.func, ast.Name) and facts.binding(call.func.id, call.func) is function:
            yield call, facts
    yield from _imported_calls(function, facts)


def _imported_calls(function: Function, facts: MappingShapeFacts) -> Iterator[tuple[ast.Call, MappingShapeFacts]]:
    project = facts.context.session.project
    if project is None or not isinstance(facts.context.parents.get(function), ast.Module):
        return
    owner = project.unit(facts.context.path)
    if owner is None or owner.module is None or project.source_unit(owner.module) is not owner:
        return
    symbol = SymbolRef(owner.module, function.name)
    module_tail = owner.module.rpartition(".")[2]
    for unit in project.source_units:
        if unit is owner or is_test_path(unit.path) or not _imports_symbol(unit, symbol, module_tail):
            continue
        caller = MappingShapeFacts(PythonFileContext(unit.path, unit.source, facts.context.session))
        if (
            caller.context.tree is None
            or caller.context.generated
            or caller.provenance.dynamic_namespace
            or caller.provenance.wildcard
        ):
            continue
        for call in caller.context.nodes(ast.Call):
            if project.resolve(unit, call.func) == symbol and _stable_import(call.func, caller):
                yield call, caller


def _imports_symbol(unit: SourceUnit, symbol: SymbolRef, module_tail: str) -> bool:
    text = unit.prefilter_text
    if symbol.name not in text and module_tail not in text:
        return False
    return any(reference == symbol or reference == SymbolRef(symbol.module, "") for reference in unit.imports.values())


def _stable_import(node: ast.expr, facts: MappingShapeFacts) -> bool:
    root = node.value if isinstance(node, ast.Attribute) else node
    return (
        isinstance(root, ast.Name)
        and isinstance(binding := facts.binding(root.id, root), ast.alias)
        and isinstance(facts.provenance.scope(binding), ast.Module)
        and root.id not in facts.provenance.external_bindings | facts.provenance.mutated
    )


def _call_arguments(call: ast.Call, function: Function) -> dict[str, ast.expr]:
    positional = [*function.args.posonlyargs, *function.args.args]
    if len(call.args) > len(positional) or any(isinstance(arg, ast.Starred) for arg in call.args):
        return {}
    resolved = {param.arg: arg for param, arg in zip(positional, call.args, strict=False)}
    allowed = {param.arg for param in [*function.args.args, *function.args.kwonlyargs]}
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg not in allowed or keyword.arg in resolved:
            return {}
        resolved[keyword.arg] = keyword.value
    return resolved


def _group(value: ast.expr, call: ast.Call, facts: MappingShapeFacts) -> _CallGroup:
    binding = facts.binding(value.id, value) if isinstance(value, ast.Name) else None
    return _CallGroup(facts.context, facts.callbacks.enclosing_function(call), binding or ast.unparse(value))


def _field_description(accessor: _Accessor, arguments: Mapping[str, ast.expr], function: Function) -> str:
    field_type = accessor.field_type
    default = accessor.default
    if isinstance(default, ast.Name):
        default = arguments.get(default.id) or _parameter_default(default.id, function)
    return f"{field_type} = {ast.unparse(default)}" if isinstance(default, ast.Constant) else field_type


def _parameter_default(name: str, function: Function) -> ast.expr | None:
    positional = [*function.args.posonlyargs, *function.args.args]
    for parameter, default in zip(reversed(positional), reversed(function.args.defaults), strict=False):
        if parameter.arg == name:
            return default
    return next(
        (
            default
            for parameter, default in zip(function.args.kwonlyargs, function.args.kw_defaults, strict=True)
            if parameter.arg == name
        ),
        None,
    )


def _in_returned_dictionary(call: ast.Call, context: PythonFileContext) -> bool:
    parent = context.parents.get(call)
    while parent is not None and not isinstance(parent, ast.stmt | ast.Lambda):
        if isinstance(parent, ast.Dict) and isinstance(context.parents.get(parent), ast.Return):
            return True
        parent = context.parents.get(parent)
    return False


def _group_name(group: _CallGroup, *, returned_record: bool) -> str:
    caller = group.caller
    if caller is None:
        return group.context.path.stem
    if not returned_record:
        return caller.name
    facts = MappingShapeFacts(group.context)
    match caller.returns:
        case ast.Name(id=name) as annotation if isinstance(
            declaration := facts.binding(name, annotation), ast.ClassDef
        ):
            if any(
                facts.qualified(base, base) in {"typing.TypedDict", "typing_extensions.TypedDict"}
                for base in declaration.bases
            ):
                return name
        case _:
            pass
    return caller.name
