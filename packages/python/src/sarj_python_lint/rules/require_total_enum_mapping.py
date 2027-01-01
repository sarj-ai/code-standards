from __future__ import annotations

import ast
from dataclasses import dataclass
from itertools import chain
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from typing import Literal

    from sarj_python_lint._analysis_session import AnalysisSession
    from sarj_python_lint.rules._project_index import SourceUnit


type _TableUse = Literal["indexed", "sparse", "get-read", "qualified-index", "opaque"]
type _TableAccess = Literal["indexed", "get-read", "unobserved"]


_WRAPPERS = frozenset({"typing.Final", "typing_extensions.Final", "typing.ClassVar", "typing_extensions.ClassVar"})
_ANNOTATED = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_LITERAL = frozenset({"typing.Literal", "typing_extensions.Literal"})
_SAFE_ENUM_DECORATORS = frozenset({"enum.unique", "typing.final", "typing_extensions.final"})
_SAFE_METHOD_DECORATORS = frozenset(
    {
        "builtins.property",
        "builtins.classmethod",
        "builtins.staticmethod",
        "typing.override",
        "typing_extensions.override",
        "typing.final",
        "typing_extensions.final",
    }
)
_READONLY_CONSTRUCTORS = frozenset({"types.MappingProxyType", "frozendict.frozendict"})
_MAPPINGS = _READONLY_CONSTRUCTORS | {
    "builtins.dict",
    "collections.OrderedDict",
    "collections.abc.Mapping",
    "typing.Dict",
    "typing.Mapping",
    "typing.OrderedDict",
}
_ENUM_BASES = frozenset({"enum.Enum", "enum.IntEnum", "enum.StrEnum"})
_SPARSE_METHODS = frozenset({"items", "keys", "values"})
_MIN_LITERAL_KEYS = 2
_EXAMPLE_TYPES = (
    "from enum import StrEnum\nfrom typing import Final, Literal\n\n"
    "class Acceptance(StrEnum):\n    JOINED = 'joined'\n    MEMBER = 'member'\n    CLOSED = 'closed'\n\n"
)
_EXAMPLE_ENTRIES = " = {Acceptance.JOINED: 'added', Acceptance.MEMBER: 'already a member'}\n"


@final
class RequireTotalEnumMapping(ProjectRule):
    id = "require-total-enum-mapping"
    code = "SARJ600"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Cover every member of the declared key type in a constant dispatch mapping.",
        rationale="A dispatch mapping with an omitted key can raise KeyError even when the lookup key satisfies its annotation.",
        remediation="Add the missing entries or narrow the key type to a Literal alias of the covered keys.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks direct module and class assignments with a dict display or a resolved read-only wrapper. Test files and generated sources are excluded.",
            "Resolves direct standard enum declarations with static string or integer values, or uniform auto() values, and string Literal domains.",
            "Skips ambiguous declarations, computed or spread keys, mutable or escaping tables, and tables used only for guarded subscript lookups or enumeration (`.items()`, `.keys()`, `.values()`, membership checks). Sparse enum/Literal mappings read via `.get()` emit an error to narrow the key type or include explicit `None` entries; total enum mappings read via `.get(key, ...)` where `key` is annotated as that exact enum emit an error to prefer total subscript lookup `TABLE[key]`. A sparse table from an enum to its own members that is read as `TABLE.get(key, key)` replaces a few members on purpose and is skipped.",
            "Warns when a private module mapping declared with `str` keys is only read by subscript with a parameter, loop value or field of this module's classes that is declared as a string Literal covering every key. Keys read through an imported class, a longer attribute path or an Enum's `.value` are not resolved.",
        ),
        examples={
            "missing-acceptance": RuleExample(
                title="A dispatch table omits an acceptance status",
                outcome=ExampleOutcome.MATCH,
                files={
                    "case.py": _EXAMPLE_TYPES
                    + "STATUS: Final[dict[Acceptance, str]]"
                    + _EXAMPLE_ENTRIES
                    + "\ndef status(acceptance: Acceptance) -> str:\n    return STATUS[acceptance]\n"
                },
                focus_path="case.py",
                expected_count=1,
                public=True,
            ),
            "str-keyed-refusals": RuleExample(
                title="A table keyed by str hides which reasons it covers",
                outcome=ExampleOutcome.MATCH,
                files={
                    "case.py": "from collections.abc import Mapping\nfrom dataclasses import dataclass\n"
                    "from typing import Final, Literal\n\n\n"
                    "@dataclass(frozen=True)\nclass Refusal:\n    reason: Literal['closed', 'full']\n\n\n"
                    "_REFUSALS: Final[Mapping[str, str]] = {'closed': 'The library is closed', 'full': 'No seats left'}\n\n\n"
                    "def describe(refusal: Refusal) -> str:\n    return _REFUSALS[refusal.reason]\n"
                },
                focus_path="case.py",
                expected_count=1,
                public=True,
                scenario="str-keys",
            ),
            "literal-keyed-refusals": RuleExample(
                title="The table names the reasons it covers",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "case.py": "from collections.abc import Mapping\nfrom dataclasses import dataclass\n"
                    "from typing import Final, Literal\n\n"
                    "type Reason = Literal['closed', 'full']\n\n\n"
                    "@dataclass(frozen=True)\nclass Refusal:\n    reason: Reason\n\n\n"
                    "_REFUSALS: Final[Mapping[Reason, str]] = {'closed': 'The library is closed', 'full': 'No seats left'}\n\n\n"
                    "def describe(refusal: Refusal) -> str:\n    return _REFUSALS[refusal.reason]\n"
                },
                focus_path="case.py",
                expected_count=0,
                public=True,
                scenario="str-keys",
            ),
            "narrow-acceptance-domain": RuleExample(
                title="A Literal alias documents the covered members",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "case.py": _EXAMPLE_TYPES
                    + "type AutoAcceptance = Literal[Acceptance.JOINED, Acceptance.MEMBER]\n"
                    + "STATUS: Final[dict[AutoAcceptance, str]]"
                    + _EXAMPLE_ENTRIES
                },
                focus_path="case.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        candidates = [node for node in context.nodes(ast.AnnAssign) if _table_assignment(node, context)]
        if not candidates or context.has_wildcard_import or context.dynamic_namespace:
            return []
        facts = AnnotationOrigins(context)
        findings: list[Diagnostic] = []
        for node in candidates:
            findings.extend(_findings(node, facts))
        return findings


def _table_assignment(node: ast.AnnAssign, context: PythonFileContext) -> bool:
    match node.value:
        case ast.Dict() | ast.Call(args=[ast.Dict()], keywords=[]):
            pass
        case _:
            return False
    owner = context.parents.get(node)
    while isinstance(owner, ast.ClassDef):
        owner = context.parents.get(owner)
    return owner is context.tree


def _findings(node: ast.AnnAssign, facts: AnnotationOrigins) -> list[Diagnostic]:
    target = node.target
    if not isinstance(target, ast.Name) or facts.binding(target.id, target) is not target:
        return []
    key = _mapping_key(node.annotation, facts)
    if key is None:
        return []
    value = node.value
    if not isinstance(value, ast.Dict):
        match value:
            case ast.Call(func=wrapper, args=[ast.Dict() as entries], keywords=[]) if (
                facts.qualified(wrapper, wrapper) in _READONLY_CONSTRUCTORS
            ):
                value = entries
            case _:
                return []
    if facts.builtin(key, "str", node.annotation):
        return _untyped_key_findings(target, value, node.annotation, facts)
    if (domain := _resolve_key_domain(key, node.annotation, value, facts)) is None:
        return []
    if domain.missing:
        if (access := _table_access(target, value, facts)) is None:
            return []
        if access == "get-read":
            return [
                Diagnostic(
                    path=facts.context.path,
                    line=node.annotation.lineno,
                    col=node.annotation.col_offset + 1,
                    code=RequireTotalEnumMapping.code,
                    message=(
                        f"Mapping {target.id!r} omits declared keys {', '.join(domain.missing)} and is read via `.get()`. "
                        "Narrow the key type to `Literal[...]` or make the mapping total (e.g. with explicit `None` entries) so new members force a decision."
                    ),
                    severity=Severity.ERROR,
                )
            ]
        use = " A subscript read in this module requires the key to be present." if access == "indexed" else ""
        return [
            Diagnostic(
                path=facts.context.path,
                line=node.annotation.lineno,
                col=node.annotation.col_offset + 1,
                code=RequireTotalEnumMapping.code,
                message=f"Mapping {target.id!r} omits declared keys {', '.join(domain.missing)}. Add entries or narrow the key type.{use}",
                severity=Severity.ERROR,
            )
        ]
    if domain.enum_reference is None or domain.enum_name is None:
        return []
    return _redundant_total_get_findings(target, value, domain.enum_reference, domain.enum_name, facts)


def _untyped_key_findings(
    target: ast.Name, entries: ast.Dict, annotation: ast.expr, facts: AnnotationOrigins
) -> list[Diagnostic]:
    keys = {key.value for key in entries.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)}
    if (
        len(keys) < _MIN_LITERAL_KEYS
        or len(keys) != len(entries.keys)
        or not target.id.startswith("_")
        or facts.provenance.scope(target) is not facts.context.tree
        or target.id in facts.provenance.external_bindings
    ):
        return []
    reads = list(_table_reads(target, facts))
    uses = {_table_use(read, entries, facts) for read in reads}
    if "indexed" not in uses or not uses <= {"indexed", "sparse"}:
        return []
    parents = facts.context.parents
    lookups = [lookup for read in reads if isinstance(lookup := parents.get(read), ast.Subscript)]
    if not all(keys <= _declared_strings(lookup.slice, facts) for lookup in lookups):
        return []
    return [
        Diagnostic(
            path=facts.context.path,
            line=annotation.lineno,
            col=annotation.col_offset + 1,
            code=RequireTotalEnumMapping.code,
            message=(
                f"Mapping {target.id!r} is keyed by `str`, but `{ast.unparse(lookups[0].slice)}` is declared as a "
                "`Literal`. Key the mapping by a `Literal` of the values it covers so a missing entry is reported."
            ),
            severity=Severity.WARNING,
        )
    ]


def _declared_strings(key: ast.expr, facts: AnnotationOrigins) -> frozenset[str]:
    match key:
        case ast.Name():
            annotation = _value_annotation(key, facts)
            return frozenset() if annotation is None else _literal_strings(annotation, facts)
        case ast.Attribute(value=ast.Name() as owner, attr=field):
            fields = [
                statement.annotation
                for declaring in _value_classes(owner, facts)
                for statement in declaring.body
                if isinstance(statement, ast.AnnAssign)
                and isinstance(statement.target, ast.Name)
                and statement.target.id == field
            ]
            values = [_literal_strings(annotation, facts) for annotation in fields]
            return frozenset(chain.from_iterable(values)) if all(values) else frozenset()
        case _:
            return frozenset()


def _value_annotation(value: ast.Name, facts: AnnotationOrigins) -> ast.expr | None:
    parents = facts.context.parents
    match parents.get(facts.binding(value.id, value) or value):
        case ast.comprehension(target=ast.Name(id=name), iter=ast.Name() as items) if name == value.id:
            source = items
        case _:
            source = value
    binding = facts.provenance.runtime_binding(source.id, source)
    if binding is None:
        return None
    match parents.get(binding):
        case ast.For(target=target, iter=ast.Name() as items) if target is binding and source is value:
            binding = facts.provenance.runtime_binding(items.id, items)
        case _:
            pass
    return None if binding is None else _binding_annotation(binding, facts)


def _value_classes(value: ast.Name, facts: AnnotationOrigins) -> list[ast.ClassDef]:
    if (annotation := _value_annotation(value, facts)) is None:
        return []
    classes: list[ast.ClassDef] = []
    pending = [(annotation, annotation)]
    expanded: set[ast.expr] = set()
    while pending:
        expression, at = pending.pop()
        if expression in expanded or (parsed := facts.context.annotation_semantics.parse(expression)) is None:
            continue
        expanded.add(expression)
        for name in (node for node in walk(parsed) if isinstance(node, ast.Name)):
            if (alias := facts.alias_value(name, at)) is not None:
                pending.append((alias, alias))
            elif isinstance(declaring := facts.binding(name.id, at), ast.ClassDef):
                classes.append(declaring)
    return classes


def _literal_strings(annotation: ast.expr, facts: AnnotationOrigins) -> frozenset[str]:
    parsed = _unwrap_annotation_wrappers(facts.context.annotation_semantics.parse(annotation), annotation, facts)
    at: ast.expr = annotation
    if isinstance(parsed, ast.Name | ast.Attribute):
        match _declaration(_reference(parsed, annotation, facts), facts):
            case _Declaration(node=ast.Name() as alias, facts=origin):
                facts, at, parsed = origin, alias, origin.alias_value(alias, alias)
            case _:
                return frozenset()
    match parsed:
        case ast.Subscript(value=kind, slice=values) if facts.qualified(kind, at) in _LITERAL:
            items = values.elts if isinstance(values, ast.Tuple) else [values]
            strings = [item.value for item in items if isinstance(item, ast.Constant) and isinstance(item.value, str)]
            return frozenset(strings) if len(strings) == len(items) else frozenset()
        case _:
            return frozenset()


def _unwrap_annotation_wrappers(node: ast.expr | None, at: ast.expr, facts: AnnotationOrigins) -> ast.expr | None:
    current = node
    while isinstance(current, ast.Subscript):
        qualified = facts.qualified(current.value, at)
        if qualified in _WRAPPERS:
            current = current.slice
        elif qualified in _ANNOTATED and isinstance(current.slice, ast.Tuple) and current.slice.elts:
            current = current.slice.elts[0]
        else:
            break
    return current


def _mapping_key(annotation: ast.expr, facts: AnnotationOrigins) -> ast.expr | None:
    node = _unwrap_annotation_wrappers(facts.context.annotation_semantics.parse(annotation), annotation, facts)
    match node:
        case ast.Subscript(value=kind, slice=ast.Tuple(elts=[key, _])) if facts.qualified(
            kind, annotation
        ) in _MAPPINGS or facts.builtin(kind, "dict", annotation):
            return _unwrap_annotation_wrappers(key, annotation, facts)
        case _:
            return None


def _reference(node: ast.expr, at: ast.expr, facts: AnnotationOrigins) -> ast.AST | SymbolRef | None:
    root = node
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or root.id in facts.provenance.mutated | facts.provenance.external_bindings:
        return None
    binding = facts.binding(root.id, at)
    if not isinstance(binding, ast.alias):
        return binding if root is node else None
    if qualified := import_name_for_binding(node, binding, facts.context.parents.get(binding)):
        module, _, name = qualified.rpartition(".")
        return SymbolRef(module, name)
    project = facts.context.session.project
    if project is not None and (unit := project.unit(facts.context.path)) is not None:
        return project.resolve(unit, node)
    return None


@dataclass(frozen=True, slots=True)
class _Declaration:
    node: ast.AST
    facts: AnnotationOrigins


@dataclass(frozen=True, slots=True)
class _KeyDomain:
    missing: tuple[str, ...]
    enum_reference: ast.AST | SymbolRef | None = None
    enum_name: str | None = None


def _resolve_key_domain(key: ast.expr, at: ast.expr, entries: ast.Dict, facts: AnnotationOrigins) -> _KeyDomain | None:
    match key:
        case ast.Subscript():
            missing = _missing_literal_keys(key, at, entries, facts, facts)
            return _KeyDomain(missing=tuple(missing)) if missing else None
        case ast.Name() | ast.Attribute():
            pass
        case _:
            return None
    reference = _reference(key, at, facts)
    match _declaration(reference, facts):
        case _Declaration(node=ast.ClassDef() as enum, facts=origin):
            if members := _enum_members(enum, origin):
                if (missing := _missing_enum_members(entries, members, reference, facts)) is None:
                    return None
                return _KeyDomain(missing=tuple(missing), enum_reference=reference, enum_name=enum.name)
        case _Declaration(node=ast.Name() as alias, facts=origin):
            value = origin.alias_value(alias, alias)
            match origin.context.parents.get(alias):
                case ast.Assign(targets=[target], value=literal) if target is alias:
                    value = literal
                case _:
                    pass
            if isinstance(value, ast.Subscript):
                missing = _missing_literal_keys(value, value, entries, origin, facts)
                return _KeyDomain(missing=tuple(missing)) if missing else None
        case _:
            pass
    return None


def _declaration(reference: ast.AST | SymbolRef | None, facts: AnnotationOrigins) -> _Declaration | None:
    match reference:
        case ast.AST():
            return _Declaration(reference, facts)
        case None:
            return None
        case SymbolRef():
            pass
    project = facts.context.session.project
    if project is None:
        return None
    unit = project.source_unit(reference.module)
    if unit is None or unit.tree is None:
        return None
    context = PythonFileContext(unit.path, unit.source, facts.context.session)
    inventory = context.binding_inventory
    match inventory.bindings.get(unit.tree, {}).get(reference.name, ()):
        case [binding] if (
            not inventory.wildcard
            and reference.name not in inventory.mutated | inventory.external_bindings
            and not context.dynamic_namespace
        ):
            return _Declaration(binding, AnnotationOrigins(context))
        case _:
            return None


def _missing_literal_keys(
    node: ast.Subscript,
    at: ast.expr,
    entries: ast.Dict,
    literal_facts: AnnotationOrigins,
    entry_facts: AnnotationOrigins,
) -> list[str]:
    if literal_facts.qualified(node.value, at) not in _LITERAL or not isinstance(node.slice, ast.Tuple):
        return []
    items = node.slice.elts
    if (missing_str := _missing_string_literals(items, entries)) is not None:
        return missing_str
    if (missing_int := _missing_int_literals(items, entries)) is not None:
        return missing_int
    return _missing_enum_literals(items, entries, literal_facts, entry_facts)


def _missing_string_literals(items: Sequence[ast.expr], entries: ast.Dict) -> list[str] | None:
    domain: set[str] = set()
    for item in items:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
            return None
        domain.add(item.value)
    if len(domain) < _MIN_LITERAL_KEYS:
        return []
    covered: set[str] = set()
    for key in entries.keys:
        if not isinstance(key, ast.Constant) or not isinstance(key.value, str) or key.value not in domain:
            return []
        covered.add(key.value)
    return sorted(map(repr, domain - covered))


def _int_literal(node: ast.expr) -> int | None:
    match node:
        case ast.Constant(value=int() as number) if not isinstance(number, bool):
            return number
        case ast.UnaryOp(op=ast.USub() | ast.UAdd() as op, operand=ast.Constant(value=int() as number)) if (
            not isinstance(number, bool)
        ):
            return -number if isinstance(op, ast.USub) else number
        case _:
            return None


def _missing_int_literals(items: Sequence[ast.expr], entries: ast.Dict) -> list[str] | None:
    domain: set[int] = set()
    for item in items:
        if (number := _int_literal(item)) is None:
            return None
        domain.add(number)
    if len(domain) < _MIN_LITERAL_KEYS:
        return []
    covered: set[int] = set()
    for key in entries.keys:
        if key is None or (number := _int_literal(key)) is None or number not in domain:
            return []
        covered.add(number)
    return [repr(value) for value in sorted(domain - covered)]


def _missing_enum_literals(
    items: Sequence[ast.expr],
    entries: ast.Dict,
    literal_facts: AnnotationOrigins,
    entry_facts: AnnotationOrigins,
) -> list[str]:
    enum_ref: ast.AST | SymbolRef | None = None
    requested: list[str] = []
    for item in items:
        if not isinstance(item, ast.Attribute):
            return []
        ref = _reference(item.value, item, literal_facts)
        if ref is None or (enum_ref is not None and ref != enum_ref):
            return []
        enum_ref = ref
        requested.append(item.attr)
    if enum_ref is None:
        return []
    declaration = _declaration(enum_ref, literal_facts)
    if declaration is None or not isinstance(declaration.node, ast.ClassDef):
        return []
    members = _enum_members(declaration.node, declaration.facts)
    if members is None or any(name not in members for name in requested):
        return []
    subset = {name: members[name] for name in requested}
    if len(set(subset.values())) < _MIN_LITERAL_KEYS:
        return []
    missing = _missing_enum_members(entries, subset, enum_ref, entry_facts)
    return [] if missing is None else missing


def _enum_members(enum: ast.ClassDef, facts: AnnotationOrigins) -> dict[str, str | int | ast.Call] | None:
    if (qualified := _enum_base_kind(enum, facts)) is None:
        return None
    members: dict[str, str | int | ast.Call] = {}
    for statement in enum.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                member = (
                    members.get(value.id) if isinstance(value, ast.Name) else _member_value(value, facts, qualified)
                )
                if member is None or name.startswith("_") or name in members:
                    return None
                members[name] = member
            case ast.Expr(value=ast.Constant(value=str())) | ast.Pass():
                continue
            case ast.FunctionDef() as method if _is_safe_enum_method(method, facts, members):
                continue
            case _:
                return None
    return members if len({isinstance(value, ast.Call) for value in members.values()}) <= 1 else None


def _enum_base_kind(enum: ast.ClassDef, facts: AnnotationOrigins) -> str | None:
    if enum.keywords or any(facts.qualified(dec, dec) not in _SAFE_ENUM_DECORATORS for dec in enum.decorator_list):
        return None
    if len(enum.bases) == 1:
        [base] = enum.bases
        qualified = facts.qualified(base, base)
        return qualified if qualified in _ENUM_BASES else None
    if len(enum.bases) == _MIN_LITERAL_KEYS:
        first, second = enum.bases
        if facts.qualified(second, second) == "enum.Enum":
            if facts.builtin(first, "str", first):
                return "enum.StrEnum"
            if facts.builtin(first, "int", first):
                return "enum.IntEnum"
    return None


def _is_safe_enum_method(func: ast.FunctionDef, facts: AnnotationOrigins, members: Mapping[str, object]) -> bool:
    if func.name.startswith("_") or func.name in members:
        return False
    return all(
        facts.qualified(dec, dec) in _SAFE_METHOD_DECORATORS
        or (
            isinstance(dec, ast.Name)
            and dec.id in {"property", "classmethod", "staticmethod"}
            and facts.builtin(dec, dec.id, dec)
        )
        for dec in func.decorator_list
    )


def _member_value(value: ast.expr, facts: AnnotationOrigins, base: str) -> str | int | ast.Call | None:
    if (number := _int_literal(value)) is not None and base != "enum.StrEnum":
        return number
    match value:
        case ast.Constant(value=str() as text) if base != "enum.IntEnum":
            return text
        case ast.Call(func=callee, args=[], keywords=[]) if facts.qualified(callee, callee) == "enum.auto":
            return value
        case _:
            return None


def _missing_enum_members(
    entries: ast.Dict,
    members: Mapping[str, str | int | ast.Call],
    reference: ast.AST | SymbolRef | None,
    facts: AnnotationOrigins,
) -> list[str] | None:
    covered: set[str | int | ast.Call] = set()
    for key in entries.keys:
        if (
            not isinstance(key, ast.Attribute)
            or key.attr not in members
            or _reference(key.value, key, facts) != reference
        ):
            return None
        covered.add(members[key.attr])
    missing: list[str] = []
    for name, value in members.items():
        if value not in covered:
            missing.append(name)
            covered.add(value)
    return sorted(missing)


def _table_access(target: ast.Name, entries: ast.Dict, facts: AnnotationOrigins) -> _TableAccess | None:
    if target.id in facts.provenance.external_bindings:
        return None
    uses = {_table_use(read, entries, facts) for read in _table_reads(target, facts)}
    if "opaque" in uses:
        return None
    if "indexed" in uses:
        return "indexed"
    if "get-read" in uses:
        return "get-read"
    return None if "sparse" in uses or _only_enumerated_by_importers(target, facts) else "unobserved"


def _redundant_total_get_findings(
    target: ast.Name,
    entries: ast.Dict,
    enum_reference: ast.AST | SymbolRef,
    enum_name: str,
    facts: AnnotationOrigins,
) -> list[Diagnostic]:
    if target.id in facts.provenance.external_bindings:
        return []
    reads = list(_table_reads(target, facts))
    if any(_table_use(read, entries, facts) == "opaque" for read in reads):
        return []
    diagnostics: list[Diagnostic] = []
    for read in reads:
        parent = facts.context.parents.get(read)
        if not (isinstance(parent, ast.Attribute) and parent.value is read and parent.attr == "get"):
            continue
        call = facts.context.parents.get(parent)
        if not (isinstance(call, ast.Call) and call.func is parent and call.args):
            continue
        if _expr_has_exact_enum_type(call.args[0], entries, enum_reference, facts):
            diagnostics.append(
                Diagnostic(
                    path=facts.context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=RequireTotalEnumMapping.code,
                    message=(
                        f"Mapping {target.id!r} already covers every `{enum_name}` member; "
                        f"use total subscript `{target.id}[...]` instead of `.get()`."
                    ),
                    severity=Severity.ERROR,
                )
            )
    return diagnostics


def _expr_has_exact_enum_type(
    expression: ast.expr,
    entries: ast.Dict,
    enum_reference: ast.AST | SymbolRef,
    facts: AnnotationOrigins,
) -> bool:
    if isinstance(expression, ast.Attribute):
        return _reference(expression.value, expression, facts) == enum_reference and _covered_key(
            expression, entries, facts
        )
    if (
        not isinstance(expression, ast.Name)
        or (binding := facts.provenance.runtime_binding(expression.id, expression)) is None
    ):
        return False
    owner = facts.provenance.scope(binding)
    if not isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    bindings = facts.context.runtime_bindings.lookup(owner, expression.id)
    if not bindings or len(bindings) != 1 or (annotation := _binding_annotation(binding, facts)) is None:
        return False
    parsed = _unwrap_annotation_wrappers(facts.context.annotation_semantics.parse(annotation), annotation, facts)
    if not isinstance(parsed, ast.Name | ast.Attribute):
        return False
    return _reference(parsed, annotation, facts) == enum_reference


def _binding_annotation(binding: ast.AST, facts: AnnotationOrigins) -> ast.expr | None:
    match binding:
        case ast.arg(annotation=ann):
            return ann
        case ast.Name():
            parent = facts.context.parents.get(binding)
            if isinstance(parent, ast.AnnAssign) and parent.target is binding:
                return parent.annotation
        case _:
            pass
    return None


def _table_use(read: ast.Name | ast.Attribute, entries: ast.Dict, facts: AnnotationOrigins) -> _TableUse:
    if not isinstance(read.ctx, ast.Load):
        return "opaque"
    match facts.context.parents.get(read):
        case ast.Subscript(value=receiver, ctx=ast.Load()) as subscript if receiver is read:
            if _guarded_lookup(subscript, entries, facts):
                return "sparse"
            return "indexed" if isinstance(read, ast.Name) else "qualified-index"
        case (
            ast.For(iter=receiver)
            | ast.comprehension(iter=receiver)
            | ast.Compare(comparators=[receiver], ops=[ast.In() | ast.NotIn()])
        ) if receiver is read:
            return "sparse"
        case ast.Attribute() as method if method.value is read and method.attr == "get":
            return _get_use(method, entries, facts)
        case ast.Attribute() as method if _sparse_method(read, method):
            return "sparse"
        case _:
            return "opaque"


def _get_use(method: ast.Attribute, entries: ast.Dict, facts: AnnotationOrigins) -> _TableUse:
    match facts.context.parents.get(method):
        case ast.Call(func=func, args=args, keywords=keywords) if func is method:
            keeps_other_members = not keywords and _falls_back_to_key(args) and _maps_to_own_members(entries)
            return "sparse" if keeps_other_members else "get-read"
        case _:
            return "opaque"


def _maps_to_own_members(entries: ast.Dict) -> bool:
    return all(
        isinstance(key, ast.Attribute)
        and isinstance(value, ast.Attribute)
        and ast.dump(key.value) == ast.dump(value.value)
        for key, value in zip(entries.keys, entries.values, strict=True)
    )


def _falls_back_to_key(arguments: Sequence[ast.expr]) -> bool:
    match arguments:
        case [ast.Name() | ast.Attribute() as key, default]:
            return ast.dump(key) == ast.dump(default)
        case _:
            return False


def _sparse_method(read: ast.expr, parent: ast.AST | None) -> bool:
    return isinstance(parent, ast.Attribute) and parent.value is read and parent.attr in _SPARSE_METHODS


def _table_reads(target: ast.Name, facts: AnnotationOrigins) -> Iterator[ast.Name | ast.Attribute]:
    provenance = facts.provenance
    for read in provenance.reads.get(target.id, ()):
        if (provenance.runtime_binding(target.id, read) or provenance.binding(target.id, read)) is target:
            yield read
    if isinstance(provenance.scope(target), ast.ClassDef):
        yield from (node for node in facts.context.nodes(ast.Attribute) if node.attr == target.id)


def _guarded_lookup(node: ast.Subscript, entries: ast.Dict, facts: AnnotationOrigins) -> bool:
    if _covered_key(node.slice, entries, facts) or _table_membership_guarded(node, facts):
        return True
    key = node.slice
    if not isinstance(key, ast.Name) or not isinstance(facts.provenance.runtime_binding(key.id, key), ast.arg):
        return False
    return any(
        guard and all(_covered_key(member, entries, facts) for member in guard)
        for guard in _guards_for_key(node, key, facts)
    )


def _guards_for_key(node: ast.Subscript, key: ast.Name, facts: AnnotationOrigins) -> Iterator[list[ast.expr]]:
    context = facts.context
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None:
        if (
            isinstance(parent, ast.match_case)
            and isinstance(match := context.parents.get(parent), ast.Match)
            and isinstance(match.subject, ast.Name)
            and match.subject.id == key.id
        ):
            yield _pattern_values(parent.pattern)
        if isinstance(child, ast.stmt):
            yield from (_membership_guard(statement, key.id) for statement in previous_statements(child, parent))
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return
        child = parent


def _table_membership_guarded(node: ast.Subscript, facts: AnnotationOrigins) -> bool:
    context = facts.context
    child: ast.AST = node
    while (parent := context.parents.get(child)) is not None:
        if _member_branch(parent, child, node) or (
            isinstance(child, ast.stmt)
            and any(_exits_unless_member(statement, node) for statement in previous_statements(child, parent))
        ):
            return True
        if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            return False
        child = parent
    return False


def _member_branch(parent: ast.AST, child: ast.AST, node: ast.Subscript) -> bool:
    match parent:
        case ast.If(test=test, body=body) if child in body:
            return _tests_membership(test, node, ast.In)
        case ast.If(test=test, orelse=orelse) if child in orelse:
            return _tests_membership(test, node, ast.NotIn)
        case ast.IfExp(test=test, body=body) if child is body:
            return _tests_membership(test, node, ast.In)
        case ast.IfExp(test=test, orelse=orelse) if child is orelse:
            return _tests_membership(test, node, ast.NotIn)
        case ast.BoolOp(op=ast.And(), values=values):
            if (position := next((index for index, value in enumerate(values) if value is child), None)) is None:
                return False
            return any(_tests_membership(value, node, ast.In) for value in values[:position])
        case _:
            return False


def _exits_unless_member(statement: ast.stmt, node: ast.Subscript) -> bool:
    match statement:
        case ast.If(test=test, body=[*_, ast.Raise() | ast.Return() | ast.Continue() | ast.Break()]):
            return _tests_membership(test, node, ast.NotIn)
        case _:
            return False


def _tests_membership(test: ast.expr, node: ast.Subscript, operator: type[ast.cmpop]) -> bool:
    match test:
        case ast.Compare(left=key, ops=[op], comparators=[table]):
            return (
                isinstance(op, operator)
                and ast.dump(key) == ast.dump(node.slice)
                and ast.dump(table) == ast.dump(node.value)
            )
        case _:
            return False


def _membership_guard(statement: ast.stmt, key: str) -> list[ast.expr]:
    match statement:
        case ast.If(
            test=ast.Compare(
                left=ast.Name(id=name),
                ops=[ast.NotIn()],
                comparators=[ast.Set(elts=allowed) | ast.Tuple(elts=allowed) | ast.List(elts=allowed)],
            ),
            body=[*_, ast.Raise() | ast.Return() | ast.Continue() | ast.Break()],
        ) if name == key:
            return allowed
        case _:
            return []


def _pattern_values(pattern: ast.pattern) -> list[ast.expr]:
    match pattern:
        case ast.MatchValue(value=value):
            return [value]
        case ast.MatchOr(patterns=patterns):
            values = [item.value for item in patterns if isinstance(item, ast.MatchValue)]
            return values if len(values) == len(patterns) else []
        case _:
            return []


def _covered_key(key: ast.expr, entries: ast.Dict, facts: AnnotationOrigins) -> bool:
    if (number := _int_literal(key)) is not None:
        return any(entry is not None and _int_literal(entry) == number for entry in entries.keys)
    match key:
        case ast.Constant(value=str() as text):
            return any(isinstance(entry, ast.Constant) and entry.value == text for entry in entries.keys)
        case ast.Attribute(value=owner, attr=name):
            reference = _reference(owner, key, facts)
            return any(
                isinstance(entry, ast.Attribute)
                and entry.attr == name
                and _reference(entry.value, entry, facts) == reference
                for entry in entries.keys
            )
        case _:
            return False


def _only_enumerated_by_importers(target: ast.Name, facts: AnnotationOrigins) -> bool:
    context = facts.context
    project = context.session.project
    if project is None or facts.provenance.scope(target) is not context.tree:
        return False
    unit = project.unit(context.path)
    if unit is None or unit.module is None or project.source_unit(unit.module) is not unit:
        return False
    symbol = SymbolRef(unit.module, target.id)
    uses: set[bool] = set()
    for consumer in project.source_units:
        uses.update(_consumer_sparse_uses(consumer, symbol, context.session))
    return uses == {True}


def _consumer_sparse_uses(consumer: SourceUnit, symbol: SymbolRef, session: AnalysisSession) -> set[bool]:
    if is_test_path(consumer.path) or symbol.name not in consumer.prefilter_text:
        return set()
    aliases = {name for name, ref in consumer.imports.items() if ref == symbol}
    if not aliases or consumer.tree is None:
        return set()
    origin = AnnotationOrigins(PythonFileContext(consumer.path, consumer.source, session))
    reads = chain.from_iterable(origin.provenance.reads.get(name, ()) for name in aliases)
    return {
        _sparse_method(read, origin.context.parents.get(read))
        for read in reads
        if _reference(read, read, origin) == symbol
    }
