from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    parse_or_none,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins, type_parameter_shadow
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, scope_bound_names
from sarj_python_lint.rules._ast_names import root_name, terminal_name as _leaf_name
from sarj_python_lint.rules._correlated_slots import correlated_slots
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._inherited_contract import inherited_contract
from sarj_python_lint.rules._resource_provenance import import_name_for_binding
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext


_MIN_FIELDS = 2
_ORDERING_BUILTINS = frozenset({"sorted", "min", "max"})
_RECEIVER_DECORATORS = frozenset(
    {
        "abc.abstractmethod",
        "builtins.classmethod",
        "builtins.property",
        "functools.cached_property",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_ORDERING_CALLS = frozenset(
    {
        *(f"builtins.{name}" for name in _ORDERING_BUILTINS),
        "builtins.list.sort",
        "heapq.merge",
        "heapq.nlargest",
        "heapq.nsmallest",
        "bisect.bisect",
        "bisect.bisect_left",
        "bisect.bisect_right",
        "bisect.insort",
        "bisect.insort_left",
        "bisect.insort_right",
    }
)
_DOCUMENTATION_DIR_NAMES = frozenset({"docs", "docs_src"})
_MODEL_BASES = frozenset({"pydantic.BaseModel", "pydantic.RootModel", "pydantic_settings.BaseSettings"})
_METHOD_OWNER_BASES = _MODEL_BASES | frozenset(
    {
        "abc.ABC",
        "typing.Generic",
        "typing_extensions.Generic",
        "enum.Enum",
        "enum.Flag",
        "enum.IntEnum",
        "enum.IntFlag",
        "enum.ReprEnum",
        "enum.StrEnum",
    }
)
_MODEL_HOOKS = frozenset(
    {
        "model_construct",
        "model_copy",
        "model_dump",
        "model_dump_json",
        "model_json_schema",
        "model_parametrized_name",
        "model_post_init",
        "model_rebuild",
        "model_validate",
        "model_validate_json",
        "model_validate_strings",
    }
)
_HOOK_SOURCES = frozenset(
    {
        "pydantic",
        "pydantic.fields",
        "pydantic.class_validators",
        "pydantic.deprecated.class_validators",
        "pydantic.functional_serializers",
        "pydantic.functional_validators",
    }
)
_HOOK_DECORATORS = frozenset(
    {
        "computed_field",
        "field_serializer",
        "field_validator",
        "model_serializer",
        "model_validator",
        "root_validator",
        "validator",
    }
)
_TUPLE_SOURCES = frozenset({"builtins"})
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_BUILTIN_CONTAINERS = frozenset({"dict", "frozenset", "list", "set", "tuple", "type"})
_CONTAINER_SOURCES = frozenset({"collections", "collections.abc", "types", "typing", "typing_extensions"})
_CONTAINER_SYMBOLS = frozenset(
    {
        "AbstractSet",
        "Annotated",
        "AsyncGenerator",
        "AsyncIterable",
        "AsyncIterator",
        "Awaitable",
        "Callable",
        "ChainMap",
        "ClassVar",
        "Collection",
        "Container",
        "Coroutine",
        "Counter",
        "DefaultDict",
        "Deque",
        "Dict",
        "Final",
        "FrozenSet",
        "Generator",
        "ItemsView",
        "Iterable",
        "Iterator",
        "KeysView",
        "List",
        "Mapping",
        "MappingProxyType",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "NotRequired",
        "Optional",
        "OrderedDict",
        "ReadOnly",
        "Required",
        "Reversible",
        "Sequence",
        "Set",
        "Type",
        "Union",
        "ValuesView",
        "defaultdict",
        "deque",
    }
)

_MSG = (
    "function returns a fixed positional tuple record — return a dataclass or validation model; "
    "use typing.NamedTuple only when tuple protocol compatibility is required."
)
_CORRELATED_MSG = (
    "every return pairs a fixed tag with a None or a set payload, so the tuple admits pairs this function never "
    "returns — return one variant per outcome carrying its payload (for example `Seeded(version_id) | Gone()`), "
    "or `tuple[int, int] | None` when the slots are None together; named fields do not fix correlated slots."
)


@final
class PreferNamedtupleOverTupleReturn(Rule):
    id: str = "no-positional-tuple-record"
    code: str = "SARJ026"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        summary="Fixed tuple return records should use named fields instead of positional slots.",
        rationale=(
            "A fixed tuple return makes callers remember positions and lets adjacent values be silently swapped. "
            "Named records preserve field meaning across public, private, decorated, method, and test boundaries."
        ),
        remediation=(
            "Return a frozen dataclass or validation model. Use `typing.NamedTuple` only when an exact tuple protocol is required."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        aliases=("prefer-namedtuple-over-tuple-return",),
        limitations=(
            "Generated files and documentation examples are excluded.",
            "Provenance-resolved builtin or typing fixed tuple return annotations with at least two slots are reported, including stable local aliases, quoted annotations, Annotated wrappers and optional unions in test helpers and fixtures; variadic tuples remain valid collections.",
            "Existing direct tuple records remain errors; newly resolved typing_extensions providers, local aliases, application types named Unpack and optional-union records start as warnings for adoption review.",
            "Public method returns on module-level classes start as warnings when all bases resolve directly to abc.ABC, typing or typing_extensions Generic, pydantic BaseModel or RootModel, pydantic_settings.BaseSettings or enum Enum, Flag, IntEnum, IntFlag, ReprEnum or StrEnum. Indirect bases, mixed application bases and protocols are excluded.",
            "Dunders and `@override` methods are excluded. Newly checked methods skip known model and settings hooks and directly imported Pydantic serializer, validator and computed field decorators, including import aliases. Decorator wrappers and application re-exports are not resolved. Private helpers on subclasses remain eligible unless a base class in the same module declares the same name.",
            "Tuple returns whose Optional slots are None exactly for some literal or enum-member tags at every return, or None together, receive variant advice. These are errors except on newly checked public methods.",
            "Fixed tuples nested in proven container, union, Callable and local-alias type arguments of parameters, returns and annotated variables or fields are warnings. Arguments of other generics (for example array shape parameters) are excluded.",
            "A bare name passed as `key=` excludes returns with that name in the file. Direct `key=receiver.method` references are recognized for sorted, min, max, list.sort and ordering functions from heapq and bisect. Instance `.sort` calls require a list literal, comprehension, constructor or explicit list annotation.",
            "Key methods must resolve through a local class, an inline constructor, a method receiver or a parameter annotated with the class name. Unknown decorators prevent inference from the first parameter. Direct unpacking, starred arguments, sequence patterns or indexing of the same method's result keep the finding, including on a local instance assigned from a constructor. Slicing alone does not. Callback aliases, wrappers, positional keys and indirect uses of the result are not traced.",
        ),
        examples={
            "positional-public-return": RuleExample(
                title="Public function returns a positional record",
                outcome=ExampleOutcome.MATCH,
                files={"app/profile.py": "def load_profile() -> tuple[str, int, bool]:\n    return 'Ada', 42, True\n"},
                focus_path="app/profile.py",
                expected_count=1,
                public=True,
            ),
            "named-public-return": RuleExample(
                title="Public function returns a tuple-compatible named record",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/profile.py": "from typing import NamedTuple\n\n"
                    "class Profile(NamedTuple):\n"
                    "    name: str\n"
                    "    age: int\n"
                    "    active: bool\n\n"
                    "def load_profile() -> Profile:\n"
                    "    return Profile(name='Ada', age=42, active=True)\n"
                },
                focus_path="app/profile.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        tree = context.tree
        if context.generated or _is_documentation_path(path) or tree is None or context.has_wildcard_import:
            return []
        semantics = context.annotation_semantics
        sort_keys = _sort_key_functions(context)
        findings = [
            *(
                finding
                for node in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
                for finding in _function_findings(node, context, tree, sort_keys)
            ),
            *(
                finding
                for node in context.nodes(ast.AnnAssign)
                for finding in _nested_findings(node.annotation, semantics)
            ),
        ]
        return sorted(
            (
                Diagnostic(
                    path=path,
                    line=finding.node.lineno,
                    col=finding.node.col_offset + 1,
                    code=self.code,
                    message=finding.message,
                    severity=finding.severity,
                )
                for finding in findings
                if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
            ),
            key=lambda item: (item.line, item.col),
        )


@dataclass(frozen=True, slots=True)
class _Finding:
    node: ast.stmt | ast.expr
    message: str
    severity: DiagnosticSeverity


def _function_findings(
    node: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    tree: ast.Module,
    sort_keys: Collection[str | ast.FunctionDef],
) -> Iterator[_Finding]:
    owner = context.parents.get(node)
    semantics = context.annotation_semantics
    private_method = isinstance(owner, ast.ClassDef) and bool(owner.bases) and _private_helper(node, owner, tree)
    if _is_dunder(node.name) or _declares_override(node, semantics.imports):
        return
    public_subclass = inherited_contract(owner) and not private_method
    if not public_subclass:
        yield from _parameter_findings(node.args, semantics)
    if (
        node.returns is None
        or node.name in sort_keys
        or node in sort_keys
        or (public_subclass and not _owns_public_return(node, owner, context))
    ):
        return
    if public_subclass and isinstance(owner, ast.ClassDef):
        semantics = _method_return_semantics(node.returns, owner, context)
    imports = semantics.imports
    if not any(_is_public_record_tuple(member, imports) for member in semantics.transparent_members(node.returns)):
        yield from _nested_findings(node.returns, semantics)
        return
    record = _unwrap_return_annotation(node.returns, imports, _TYPING_SOURCES)
    legacy = not inherited_contract(owner) and _is_public_record_tuple(node.returns, imports, legacy=True)
    if isinstance(record, ast.Subscript) and correlated_slots(
        node, record, semantics, context, infer_payloads=legacy or public_subclass
    ):
        yield _Finding(node, _CORRELATED_MSG, Severity.WARNING if public_subclass else Severity.ERROR)
        return
    yield _Finding(node, _MSG, Severity.ERROR if legacy else Severity.WARNING)


def _parameter_findings(arguments: ast.arguments, semantics: AnnotationSemantics) -> Iterator[_Finding]:
    for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg):
        if argument is not None:
            yield from _nested_findings(argument.annotation, semantics)


def _method_return_semantics(
    annotation: ast.expr, owner: ast.ClassDef, context: PythonFileContext
) -> AnnotationSemantics:
    semantics = context.annotation_semantics
    imports = semantics.imports
    shadowed = scope_bound_names(
        [
            statement
            for statement in owner.body
            if not isinstance(statement, ast.AnnAssign) or statement.value is not None
        ]
    )
    shadowed.update(name for name in context.type_parameter_names if type_parameter_shadow(name, annotation, context))
    if (
        shadowed.isdisjoint(imports.bindings)
        and shadowed.isdisjoint(semantics.aliases)
        and shadowed.isdisjoint(_BUILTIN_CONTAINERS)
    ):
        return semantics
    bindings = {name: target for name, target in imports.bindings.items() if name not in shadowed}
    aliases = {name: target for name, target in semantics.aliases.items() if name not in shadowed}
    return AnnotationSemantics(
        ImportIndex(MappingProxyType(bindings), imports.shadowed_names | shadowed), MappingProxyType(aliases)
    )


def _owns_public_return(
    node: ast.FunctionDef | ast.AsyncFunctionDef, owner: ast.AST | None, context: PythonFileContext
) -> bool:
    if (
        not isinstance(owner, ast.ClassDef)
        or node.name.startswith("_")
        or not isinstance(context.parents.get(owner), ast.Module)
    ):
        return False
    bases = set[str]()
    for base in owner.bases:
        target = base.value if isinstance(base, ast.Subscript) else base
        name = context.module_imports.resolved_qualified_name(target)
        root = root_name(target)
        if (
            name is None
            or name not in _METHOD_OWNER_BASES
            or root is None
            or type_parameter_shadow(root, target, context)
        ):
            return False
        bases.add(name)
    return not (
        (node.name == "settings_customise_sources" and "pydantic_settings.BaseSettings" in bases)
        or (bases & _MODEL_BASES and node.name in _MODEL_HOOKS)
        or any(_pydantic_hook(decorator, node, context) for decorator in node.decorator_list)
    )


def _pydantic_hook(
    decorator: ast.expr, node: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext
) -> bool:
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    root = root_name(target)
    if root is None or type_parameter_shadow(root, target, context):
        return False
    provenance = context.static_resource_provenance
    binding = provenance.binding(root, target)
    if binding is node:
        return context.module_imports.resolved_symbol(target, sources=_HOOK_SOURCES) in _HOOK_DECORATORS
    if binding is None and root == node.name:
        local = provenance.bindings.get(context.parents[node], {}).get(root, ())
        previous = [candidate for candidate in local if candidate is not node]
        if len(previous) == 1 and isinstance(previous[0], ast.alias) and previous[0].lineno < node.lineno:
            binding = previous[0]
    if not isinstance(binding, ast.alias):
        return False
    qualified = import_name_for_binding(target, binding, context.parents.get(binding))
    if qualified is None:
        return False
    module, _, name = qualified.rpartition(".")
    return module in _HOOK_SOURCES and name in _HOOK_DECORATORS


def _nested_findings(annotation: ast.expr | None, semantics: AnnotationSemantics) -> Iterator[_Finding]:
    if annotation is not None and (record := _nested_record(annotation, semantics)) is not None:
        yield _Finding(annotation, _nested_message(record), Severity.WARNING)


def _private_helper(node: ast.FunctionDef | ast.AsyncFunctionDef, owner: ast.ClassDef, tree: ast.Module) -> bool:
    if not node.name.startswith("_") or _is_dunder(node.name):
        return False
    bases = {base.id for base in owner.bases if isinstance(base, ast.Name)}
    return not any(
        isinstance(statement, ast.ClassDef)
        and statement.name in bases
        and any(
            isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)) and member.name == node.name
            for member in statement.body
        )
        for statement in tree.body
    )


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _nested_record(annotation: ast.expr, semantics: AnnotationSemantics) -> ast.Subscript | None:
    pending: list[tuple[ast.expr, frozenset[str]]] = [(annotation, frozenset())]
    while pending:
        node, seen = pending.pop()
        parsed = semantics.parse(node)
        if isinstance(parsed, ast.Name) and parsed.id in semantics.aliases:
            if parsed.id not in seen:
                pending.append((semantics.aliases[parsed.id], seen | {parsed.id}))
        elif isinstance(parsed, ast.Subscript) and _is_public_record_tuple(parsed, semantics.imports):
            return parsed
        elif parsed is not None:
            pending.extend((child, seen) for child in reversed(_type_arguments(parsed, semantics.imports)))
    return None


def _type_arguments(node: ast.expr, imports: ImportIndex) -> list[ast.expr]:
    match node:
        case ast.Subscript(value=target) if not _is_container(target, imports):
            return []
        case ast.Subscript(slice=ast.Tuple(elts=elements) | ast.List(elts=elements)):
            return elements
        case ast.Subscript(slice=element):
            return [element]
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return [left, right]
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return elements
        case _:
            return []


def _is_container(target: ast.expr, imports: ImportIndex) -> bool:
    if isinstance(target, ast.Name) and target.id in _BUILTIN_CONTAINERS and imports.builtin_is_unshadowed(target.id):
        return True
    return imports.resolved_symbol(target, sources=_CONTAINER_SOURCES) in _CONTAINER_SYMBOLS


def _declares_override(node: ast.FunctionDef | ast.AsyncFunctionDef, imports: ImportIndex) -> bool:
    return any(
        imports.resolves(decorator, sources=_TYPING_SOURCES, symbol="override") for decorator in node.decorator_list
    )


def _sort_key_functions(context: PythonFileContext) -> set[str | ast.FunctionDef]:
    keys: set[str | ast.FunctionDef] = set()
    candidates: dict[ast.Attribute, ast.Call] = {}
    for keyword in context.nodes(ast.keyword):
        if keyword.arg != "key" or not isinstance(call := context.parents.get(keyword), ast.Call):
            continue
        match keyword.value:
            case ast.Name(id=name):
                keys.add(name)
            case ast.Attribute() as value:
                candidates[value] = call
            case _:
                continue
    if candidates:
        keys.update(_ordering_methods(candidates, context))
    return keys


def _ordering_methods(candidates: Mapping[ast.Attribute, ast.Call], context: PythonFileContext) -> set[ast.FunctionDef]:
    names = RuntimeNames(context)
    origins = AnnotationOrigins(context)
    methods: set[ast.FunctionDef] = set()
    for value, call in candidates.items():
        if not _ordering_call(call, names, origins):
            continue
        method = _key_method(value.value, value.attr, names, origins)
        if method is not None:
            methods.add(method)
    if not methods:
        return methods
    used = {method.name for method in methods}
    for call in context.nodes(ast.Call):
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in used or not _record_use(call, context):
            continue
        receiver = call.func.value
        if isinstance(receiver, ast.Name) and isinstance(assigned := names.assigned_value(receiver), ast.Call):
            receiver = assigned
        method = _key_method(receiver, call.func.attr, names, origins)
        if method is not None:
            methods.discard(method)
    return methods


def _key_method(
    receiver: ast.expr, name: str, names: RuntimeNames, origins: AnnotationOrigins
) -> ast.FunctionDef | None:
    if (owner := _key_receiver(receiver, names, origins)) is None:
        return None
    members = names.inventory.bindings.get(owner, {}).get(name, ())
    return members[0] if len(members) == 1 and isinstance(members[0], ast.FunctionDef) else None


def _key_receiver(receiver: ast.expr, names: RuntimeNames, origins: AnnotationOrigins) -> ast.ClassDef | None:
    target = receiver.func if isinstance(receiver, ast.Call) else receiver
    if not isinstance(target, ast.Name):
        return None
    match names.declarations(target):
        case [ast.ClassDef() as owner]:
            return owner
        case [ast.arg() as binding] if isinstance(receiver, ast.Name):
            pass
        case _:
            return None
    context = names.context
    method = names.inventory.scope(binding)
    if isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef):
        positional = method.args.posonlyargs or method.args.args
        owner = context.parents.get(method)
        if (
            isinstance(owner, ast.ClassDef)
            and positional
            and positional[0] is binding
            and all(
                (
                    isinstance(decorator, ast.Name)
                    and decorator.id in {"classmethod", "property"}
                    and names.builtin(decorator)
                )
                or names.imported_qualified(decorator) in _RECEIVER_DECORATORS
                for decorator in method.decorator_list
            )
        ):
            return owner
    if binding.annotation is None:
        return None
    annotation = context.annotation_semantics.parse(binding.annotation)
    if not isinstance(annotation, ast.Name):
        return None
    annotated = _annotation_binding(annotation.id, binding.annotation, origins)
    return annotated if isinstance(annotated, ast.ClassDef) else None


def _annotation_binding(name: str, annotation: ast.expr, origins: AnnotationOrigins) -> ast.AST | None:
    if (binding := origins.binding(name, annotation)) is None:
        return None
    scope = origins.provenance.scope(binding)
    if isinstance(scope, ast.ClassDef):
        site = origins.provenance.scope(annotation)
        if site is not None and isinstance(origins.context.parents.get(annotation), ast.arg):
            site = origins.provenance.scope(site)
        if site is not scope:
            return None
    return binding


def _record_use(call: ast.Call, context: PythonFileContext) -> bool:
    match context.parents.get(call):
        case ast.Starred() as starred:
            return isinstance(context.parents.get(starred), ast.Call)
        case ast.Subscript(value=value, slice=index):
            return value is call and not isinstance(index, ast.Slice)
        case ast.Match(subject=subject, cases=cases):
            return subject is call and any(isinstance(case.pattern, ast.MatchSequence) for case in cases)
        case ast.Assign(targets=targets, value=value):
            return value is call and any(isinstance(target, ast.Tuple | ast.List) for target in targets)
        case _:
            return False


def _ordering_call(call: ast.Call, names: RuntimeNames, origins: AnnotationOrigins) -> bool:
    target = call.func
    if (
        isinstance(target, ast.Name) and target.id in _ORDERING_BUILTINS and names.builtin(target)
    ) or names.imported_qualified(target) in _ORDERING_CALLS:
        return True
    return (
        isinstance(target, ast.Attribute)
        and target.attr == "sort"
        and not call.args
        and all(keyword.arg in {"key", "reverse"} for keyword in call.keywords)
        and _list_receiver(target.value, names, origins)
    )


def _list_receiver(receiver: ast.expr, names: RuntimeNames, origins: AnnotationOrigins) -> bool:
    match receiver:
        case ast.Attribute():
            return _list_field(receiver, names, origins)
        case ast.Name():
            sites = [
                item if isinstance(item, ast.arg) else names.context.parents.get(item)
                for item in names.declarations(receiver)
                if not isinstance(names.context.parents.get(item), ast.AugAssign)
            ]
        case _:
            return _list_value(receiver, names)
    match sites:
        case [ast.arg(annotation=ast.expr() as annotation)]:
            return _list_annotation(annotation, origins)
        case [ast.AnnAssign(annotation=annotation, value=value)]:
            return _list_annotation(annotation, origins) or _list_value(value, names)
        case [ast.AnnAssign(annotation=annotation, value=None), ast.Assign()]:
            return _list_annotation(annotation, origins)
        case [ast.arg(annotation=ast.expr() as annotation), ast.Assign(value=value)]:
            return _list_annotation(annotation, origins) and _list_value(value, names)
        case _:
            return _list_value(names.assigned_value(receiver), names)


def _list_value(value: ast.expr | None, names: RuntimeNames) -> bool:
    if not isinstance(value, ast.Call):
        return isinstance(value, ast.List | ast.ListComp)
    target = value.func.value if isinstance(value.func, ast.Subscript) else value.func
    return names.imported_qualified(target) == "builtins.list"


def _list_field(receiver: ast.Attribute, names: RuntimeNames, origins: AnnotationOrigins) -> bool:
    if (owner := _key_receiver(receiver.value, names, origins)) is None:
        return False
    for assignment in names.context.nodes(ast.AnnAssign):
        match assignment.target:
            case ast.Name(id=name) if name == receiver.attr and names.inventory.scope(assignment) is owner:
                return _list_annotation(assignment.annotation, origins)
            case ast.Attribute(value=target, attr=name) if name == receiver.attr:
                if _key_receiver(target, names, origins) is owner:
                    return _list_annotation(assignment.annotation, origins)
            case _:
                continue
    return False


def _list_annotation(annotation: ast.expr, origins: AnnotationOrigins) -> bool:
    parsed = origins.context.annotation_semantics.parse(annotation)
    target = parsed.value if isinstance(parsed, ast.Subscript) else parsed
    if target is None:
        return False
    if origins.builtin(target, "list", annotation):
        return True
    root = root_name(target)
    return (
        root is not None
        and _annotation_binding(root, annotation, origins) is not None
        and origins.qualified(target, annotation) in {"builtins.list", "typing.List"}
    )


def _nested_message(record: ast.Subscript) -> str:
    return (
        f"`{ast.unparse(record)}` is a positional record — name its fields with a frozen dataclass or validation "
        "model, or use `tuple[T, ...]` for a homogeneous sequence (typing.NamedTuple only when tuple protocol "
        "compatibility is required)."
    )


def _is_documentation_path(path: Path) -> bool:
    return any(part.lower() in _DOCUMENTATION_DIR_NAMES for part in path.parts)


def _is_public_record_tuple(annotation: ast.expr, imports: ImportIndex, *, legacy: bool = False) -> bool:
    typing_sources = frozenset({"typing"}) if legacy else _TYPING_SOURCES
    annotation = _unwrap_return_annotation(annotation, imports, typing_sources)
    if not isinstance(annotation, ast.Subscript) or not isinstance(annotation.slice, ast.Tuple):
        return False
    target = annotation.value
    is_tuple = (
        (isinstance(target, ast.Name) and target.id == "tuple" and imports.builtin_is_unshadowed("tuple"))
        or imports.resolves(target, sources=_TUPLE_SOURCES, symbol="tuple")
        or imports.resolves(target, sources=typing_sources, symbol="Tuple")
    )
    if not is_tuple:
        return False
    fields = annotation.slice.elts
    return len(fields) >= _MIN_FIELDS and not any(_is_variadic_field(field, imports, legacy=legacy) for field in fields)


def _unwrap_return_annotation(annotation: ast.expr, imports: ImportIndex, typing_sources: frozenset[str]) -> ast.expr:
    if isinstance(annotation, ast.Constant) and isinstance(annotation.value, str):
        parsed = parse_or_none(Path("annotation.py"), f"value: {annotation.value}")
        if parsed is not None and isinstance(parsed.body[0], ast.AnnAssign):
            return parsed.body[0].annotation
    if (
        isinstance(annotation, ast.Subscript)
        and imports.resolves(annotation.value, sources=typing_sources, symbol="Annotated")
        and isinstance(annotation.slice, ast.Tuple)
        and annotation.slice.elts
    ):
        return _unwrap_return_annotation(annotation.slice.elts[0], imports, typing_sources)
    return annotation


def _is_variadic_field(node: ast.expr, imports: ImportIndex, *, legacy: bool) -> bool:
    return (
        isinstance(node, ast.Starred)
        or (
            isinstance(node, ast.Subscript)
            and (
                imports.resolves(node.value, sources=frozenset({"typing", "typing_extensions"}), symbol="Unpack")
                or (legacy and _leaf_name(node.value) == "Unpack")
            )
        )
        or (isinstance(node, ast.Constant) and node.value is Ellipsis)
    )
