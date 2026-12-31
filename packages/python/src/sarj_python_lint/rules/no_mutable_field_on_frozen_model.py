import ast
from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, ClassVar, Final, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, module_rebindings
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import expression_root, root_name, terminal_name
from sarj_python_lint.rules._immutable_default_fix import immutable_default_fixes
from sarj_python_lint.rules._imports import ambiguous_import_names
from sarj_python_lint.rules._model_scope import (
    field_call,
    field_statements,
    is_classvar,
    module_config_constants,
    pydantic_models,
)
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules.no_generic_json_parser import open_root_model


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity, Fix
    from sarj_python_lint.rules._model_scope import ModelClass


_FROZEN_WORD_RE: Final = re.compile(r"\bfrozen\b")
_DATACLASS_SOURCES: Final = frozenset({"dataclasses", "pydantic.dataclasses"})
_FINAL_DECORATORS: Final = frozenset({"typing.final", "typing_extensions.final"})
_ROOT_MODEL_SOURCES: Final = frozenset({"pydantic", "pydantic.main", "pydantic.root_model"})
_NAMED_TUPLE_SOURCES: Final = frozenset({"typing", "typing_extensions"})
_CONFIG_FACTORIES: Final = frozenset({"ConfigDict", "SettingsConfigDict", "dict"})
_NON_DATACLASS_FIELDS: Final = frozenset({"ClassVar", "InitVar", "KW_ONLY"})
_READ_ONLY_MAPPINGS: Final = frozenset({"collections.abc.Mapping", "typing.Mapping", "typing_extensions.Mapping"})
_READ_ONLY_SEQUENCES: Final = frozenset(
    {
        "collections.abc.Collection",
        "collections.abc.Iterable",
        "collections.abc.Sequence",
        "typing.Collection",
        "typing.Iterable",
        "typing.Sequence",
        "typing_extensions.Collection",
        "typing_extensions.Iterable",
        "typing_extensions.Sequence",
    }
)
_READ_ONLY_SETS: Final = frozenset(
    {
        "collections.abc.AbstractSet",
        "collections.abc.Collection",
        "collections.abc.Iterable",
        "typing.AbstractSet",
        "typing.Collection",
        "typing.Iterable",
        "typing_extensions.AbstractSet",
        "typing_extensions.Collection",
        "typing_extensions.Iterable",
    }
)
_PYDANTIC_FIELD_NAMES: Final = frozenset({"pydantic.Field", "pydantic.fields.Field"})
_MUTABLE_DEFAULT_BUILTINS: Final = frozenset({"dict", "list", "set"})
_IMMUTABLE_CONTAINERS: Final = frozenset(
    {
        "builtins.frozenset",
        "builtins.tuple",
        "collections.abc.AbstractSet",
        "collections.abc.Collection",
        "collections.abc.Iterable",
        "collections.abc.Mapping",
        "collections.abc.Sequence",
        "types.MappingProxyType",
        "typing.AbstractSet",
        "typing.Collection",
        "typing.FrozenSet",
        "typing.Iterable",
        "typing.Mapping",
        "typing.Sequence",
        "typing.Tuple",
        "typing_extensions.AbstractSet",
        "typing_extensions.Collection",
        "typing_extensions.FrozenSet",
        "typing_extensions.Iterable",
        "typing_extensions.Mapping",
        "typing_extensions.Sequence",
        "typing_extensions.Tuple",
    }
)
_MUTABLE_SEQUENCES: Final = frozenset(
    {
        "builtins.list",
        "collections.deque",
        "collections.abc.MutableSequence",
        "typing.Deque",
        "typing.List",
        "typing.MutableSequence",
        "typing_extensions.Deque",
        "typing_extensions.List",
        "typing_extensions.MutableSequence",
    }
)
_MUTABLE_MAPPINGS: Final = frozenset(
    {
        "builtins.dict",
        "collections.Counter",
        "collections.OrderedDict",
        "collections.defaultdict",
        "collections.abc.MutableMapping",
        "typing.Counter",
        "typing.DefaultDict",
        "typing.Dict",
        "typing.MutableMapping",
        "typing.OrderedDict",
        "typing_extensions.Counter",
        "typing_extensions.DefaultDict",
        "typing_extensions.Dict",
        "typing_extensions.MutableMapping",
        "typing_extensions.OrderedDict",
    }
)
_MUTABLE_SETS: Final = frozenset(
    {
        "builtins.set",
        "collections.abc.MutableSet",
        "typing.MutableSet",
        "typing.Set",
        "typing_extensions.MutableSet",
        "typing_extensions.Set",
    }
)
_MUTABLE_BYTE_SEQUENCES: Final = frozenset({"builtins.bytearray"})
_IN_PLACE_METHODS: Final = frozenset(
    {
        "add",
        "append",
        "appendleft",
        "clear",
        "discard",
        "extend",
        "extendleft",
        "insert",
        "pop",
        "popitem",
        "popleft",
        "remove",
        "reverse",
        "setdefault",
        "sort",
        "update",
    }
)


class _ContainerKind(StrEnum):
    SEQUENCE = "sequence"
    MAPPING = "mapping"
    SET = "set"
    BYTE_SEQUENCE = "byte_sequence"


_BAD_DATACLASS = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    item_ids: list[str]
"""

_GOOD_DATACLASS = """\
from dataclasses import dataclass


@dataclass(frozen=True)
class OrderSummary:
    order_id: str
    item_ids: tuple[str, ...]
"""

_BAD_NAMED_TUPLE = """\
from typing import NamedTuple


class RefundPlan(NamedTuple):
    order_id: str
    line_ids: list[str]
"""

_GOOD_NAMED_TUPLE = """\
from typing import NamedTuple


class RefundPlan(NamedTuple):
    order_id: str
    line_ids: tuple[str, ...]
"""

_BAD_PYDANTIC = """\
from pydantic import BaseModel, ConfigDict


class FeatureFlags(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled_names: set[str]
"""

_GOOD_PYDANTIC = """\
from pydantic import BaseModel, ConfigDict


class FeatureFlags(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled_names: frozenset[str]
"""


@final
class NoMutableFieldOnFrozenModel(Rule):
    id = "no-mutable-field-on-frozen-model"
    code = "SARJ728"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Disallow mutable container fields on frozen dataclasses, Pydantic models and NamedTuples.",
        rationale=(
            "Setting `frozen=True` on a dataclass or Pydantic model, or declaring a `NamedTuple`, prevents attribute rebinding, "
            "but mutable container fields (`list`, `dict`, `set`, `bytearray`) can still be mutated in place, "
            "breaking value semantics, hashability, and shared-reference safety."
        ),
        remediation=(
            "Use immutable container annotations: `tuple[T, ...]` (or `Sequence[T]`) instead of `list[T]`, "
            "`frozenset[T]` instead of `set[T]`, `bytes` instead of `bytearray`, and `Mapping[K, V]` "
            "(or `MappingProxyType[K, V]` on dataclasses) instead of `dict[K, V]`. In Pydantic v2, "
            "`tuple[T, ...]`, `frozenset[T]`, `bytes`, and `Mapping[K, V]` validate and serialize cleanly. "
            "Strict Pydantic models validated from Python lists (request bodies, database rows) reject a list for "
            "`tuple[T, ...]` but accept it for `Sequence[T]`, so use `Sequence[T]` there. Read-only annotations "
            "(`Sequence`, `Collection`, `AbstractSet`, `Mapping`) alone are allowed. Pass `list(value)` where the field "
            "becomes a SQL array parameter, because database drivers such as psycopg adapt a tuple as a record."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "A suggestion, never applied by a bulk fix, replaces only an empty `list` or `set` default of a "
                "read-only field with `tuple` or `frozenset`. The author confirms that no caller compares the default "
                "with a list, adds a list to it, or passes it to a database driver, and that no `exclude_defaults` "
                "dump must drop a supplied empty list, because `() != []`. A field whose item type this rule "
                "reads as a mutable container gets no suggestion."
            ),
            (
                "Checks `@dataclass(..., frozen=True)`, `@pydantic.dataclasses.dataclass(..., config=...)`, "
                "and same-file Pydantic models (including frozen `RootModel[...]` outer type arguments) configured "
                "with `frozen=True` via `ConfigDict`, `SettingsConfigDict`, `model_config` dict literals, same-file "
                "module-level config constants (including `**` unpacking), inner `class Config`, class keywords, or "
                "a same-file frozen base, and classes whose base is `typing.NamedTuple`."
            ),
            (
                "Inspects outer mutable container annotations (`list`, `dict`, `set`, `bytearray`, and standard "
                "mutable sequence/mapping/set equivalents) including inside `T | None`, `Optional[T]`, `Union[...]`, "
                "`Annotated[T, ...]`, and same-file non-generic or generic PEP 695 `type` aliases "
                "(`type Alias[T] = ...`). Nested mutable containers inside immutable or read-only outer containers "
                "(for example `tuple[dict[str, str], ...]` or `Mapping[str, list[str]]`) are reported at warning."
            ),
            (
                "For a standalone frozen standard-library dataclass with a generated initializer and no "
                "`__post_init__`, a `dict`, `list` or `set` default factory triggers a warning even if the "
                "annotation cannot be resolved. Only recognized read-only types qualify for an edit."
            ),
            (
                "Excludes `ClassVar`, `InitVar`, `KW_ONLY`, Pydantic private attributes, private non-init "
                "dataclass fields (`_name: ... = field(..., init=False)`), tests, test support, and generated files. "
                "A `NamedTuple` field is skipped when the same module mutates an attribute of that name in place, "
                "directly or by passing it to a same-module function that mutates that parameter in place "
                "(accumulator records and handles into mutable structures). For a declaration with no local uses "
                "or a record constructed only in direct returns, warn when only unrelated instance methods "
                "mutate containers created by a dataclass default factory. Alias detection is incomplete. "
                "NamedTuple bases are recognized only from `typing`/`typing_extensions`. A frozen `RootModel` "
                "whose root is an open JSON parser "
                "(SARJ552: `JsonValue`, `Json`, `Any` or `object` inside the root type) is left to SARJ552, whose "
                "fix is a declarative model rather than a container swap."
            ),
        ),
        examples={
            "mutable-list-on-frozen-dataclass": RuleExample(
                scenario="frozen-dataclass",
                title="A frozen dataclass exposes a mutable list field",
                outcome=ExampleOutcome.MATCH,
                files={"app/orders.py": _BAD_DATACLASS},
                focus_path="app/orders.py",
                expected_count=1,
                public=True,
            ),
            "immutable-tuple-on-frozen-dataclass": RuleExample(
                scenario="frozen-dataclass",
                title="A frozen dataclass stores an immutable tuple field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/orders.py": _GOOD_DATACLASS},
                focus_path="app/orders.py",
                expected_count=0,
                public=True,
            ),
            "mutable-list-on-named-tuple": RuleExample(
                scenario="named-tuple",
                title="A NamedTuple record exposes a mutable list field",
                outcome=ExampleOutcome.MATCH,
                files={"app/refunds.py": _BAD_NAMED_TUPLE},
                focus_path="app/refunds.py",
                expected_count=1,
                public=True,
            ),
            "immutable-tuple-on-named-tuple": RuleExample(
                scenario="named-tuple",
                title="A NamedTuple record stores an immutable tuple field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/refunds.py": _GOOD_NAMED_TUPLE},
                focus_path="app/refunds.py",
                expected_count=0,
                public=True,
            ),
            "mutable-set-on-frozen-pydantic-model": RuleExample(
                scenario="frozen-pydantic",
                title="A frozen Pydantic model exposes a mutable set field",
                outcome=ExampleOutcome.MATCH,
                files={"app/flags.py": _BAD_PYDANTIC},
                focus_path="app/flags.py",
                expected_count=1,
                public=True,
            ),
            "immutable-frozenset-on-frozen-pydantic-model": RuleExample(
                scenario="frozen-pydantic",
                title="A frozen Pydantic model stores an immutable frozenset field",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/flags.py": _GOOD_PYDANTIC},
                focus_path="app/flags.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if _should_skip_file(context) or context.tree is None:
            return []
        classes = _iter_class_defs(context.tree)
        if not classes:
            return []
        module_configs = module_config_constants(context.tree)
        models = pydantic_models(context)
        frozen_dataclasses = _frozen_dataclasses(classes, context, module_configs)
        generic_aliases: dict[str, ast.expr] | None = None
        mutated_attributes: _AttributeMutations | None = None
        findings: list[Diagnostic] = []
        for cls in classes:
            is_pydantic_frozen = _is_frozen_pydantic(cls, models, module_configs)
            is_named_tuple = not is_pydantic_frozen and _is_named_tuple(cls, context)
            if not is_pydantic_frozen and not is_named_tuple and cls not in frozen_dataclasses:
                continue
            if generic_aliases is None:
                generic_aliases = _generic_type_aliases(context.tree)
            if is_named_tuple and mutated_attributes is None:
                mutated_attributes = _in_place_mutated_attributes(context.tree)
            findings.extend(
                _class_findings(
                    cls,
                    is_pydantic_frozen=is_pydantic_frozen,
                    is_named_tuple=is_named_tuple,
                    mutations=mutated_attributes if is_named_tuple and mutated_attributes else {},
                    context=context,
                    generic_aliases=generic_aliases,
                    code=self.code,
                )
            )
        return sorted(findings, key=lambda item: (item.line, item.col))


def mutable_frozen_model_fields(model: ast.ClassDef, context: PythonFileContext) -> list[Diagnostic]:
    return _class_findings(
        model,
        is_pydantic_frozen=True,
        is_named_tuple=False,
        mutations={},
        context=context,
        generic_aliases={} if context.tree is None else _generic_type_aliases(context.tree),
        code=NoMutableFieldOnFrozenModel.code,
    )


def _should_skip_file(context: PythonFileContext) -> bool:
    return (
        is_test_path(context.path)
        or is_test_support_path(context.path)
        or ("NamedTuple" not in context.symbol_source and _FROZEN_WORD_RE.search(context.symbol_source) is None)
        or context.generated
    )


def _iter_class_defs(tree: ast.Module) -> list[ast.ClassDef]:
    classes: list[ast.ClassDef] = []
    pending: list[ast.stmt] = list(reversed(tree.body))
    while pending:
        statement = pending.pop()
        match statement:
            case ast.ClassDef():
                classes.append(statement)
                pending.extend(reversed(statement.body))
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.With() | ast.AsyncWith():
                pending.extend(reversed(statement.body))
            case ast.If() | ast.For() | ast.AsyncFor() | ast.While():
                pending.extend(reversed(statement.orelse))
                pending.extend(reversed(statement.body))
            case ast.Try() | ast.TryStar():
                pending.extend(reversed(statement.finalbody))
                pending.extend(reversed(statement.orelse))
                for handler in reversed(statement.handlers):
                    pending.extend(reversed(handler.body))
                pending.extend(reversed(statement.body))
            case ast.Match():
                for case in reversed(statement.cases):
                    pending.extend(reversed(case.body))
            case _:
                continue
    return classes


def _is_named_tuple(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    return any(
        context.module_imports.resolves(base, sources=_NAMED_TUPLE_SOURCES, symbol="NamedTuple") for base in cls.bases
    )


type _AttributeMutations = Mapping[str, Sequence[ast.Attribute | None]]


def _in_place_mutated_attributes(tree: ast.Module) -> _AttributeMutations:
    mutations: dict[str, list[ast.Attribute | None]] = {}
    mutating = _mutating_functions(tree)
    for node in walk_ast(tree):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Attribute() as field, attr=method)) if (
                method in _IN_PLACE_METHODS
            ):
                mutations.setdefault(field.attr, []).append(field)
            case ast.Subscript(value=ast.Attribute() as field, ctx=ast.Store() | ast.Del()):
                mutations.setdefault(field.attr, []).append(field)
            case ast.AugAssign(target=ast.Attribute() as field):
                mutations.setdefault(field.attr, []).append(field)
            case ast.Call(func=ast.Name(id=callee), args=args, keywords=keywords) if callee in mutating:
                for name in _attributes_passed_to_mutated_parameters(mutating[callee], args, keywords):
                    mutations.setdefault(name, []).append(None)
            case _:
                continue
    return mutations


def _snapshot_record(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    reads = inventory.reads.get(cls.name, ())
    returned = False
    for read in reads:
        parent = context.parents.get(read)
        match parent:
            case ast.Call(func=callee) if callee is read and isinstance(context.parents.get(parent), ast.Return):
                returned = True
            case ast.FunctionDef(returns=annotation) | ast.AsyncFunctionDef(returns=annotation) if annotation is read:
                continue
            case ast.arg(arg=name):
                scope = inventory.scope(parent)
                if any(
                    inventory.scope(use) is scope and not isinstance(context.parents.get(use), ast.Attribute | ast.Call)
                    for use in inventory.reads.get(name, ())
                ):
                    return False
            case _:
                return False
    return returned or not reads


def _unrelated_instance_field(field: ast.Attribute | None, context: PythonFileContext) -> bool:
    if field is None or not isinstance(field.value, ast.Name) or field.value.id != "self":
        return False
    inventory = context.binding_inventory
    method = inventory.scope(field)
    if not isinstance(method, ast.FunctionDef | ast.AsyncFunctionDef) or method.decorator_list:
        return False
    positional = (*method.args.posonlyargs, *method.args.args)
    if (
        not positional
        or positional[0].annotation is not None
        or inventory.bindings.get(method, {}).get("self") != (positional[0],)
        or "self" in inventory.external_bindings
    ):
        return False
    owner = inventory.parents.get(method)
    if (
        not isinstance(owner, ast.ClassDef)
        or owner.bases
        or owner.keywords
        or inventory.parents.get(owner) is not context.tree
    ):
        return False
    return _owns_container(owner, field.attr, context)


def _owns_container(owner: ast.ClassDef, name: str, context: PythonFileContext) -> bool:
    bindings = context.binding_inventory.bindings.get(owner, {})
    decorators: set[str | None] = set()
    for item in owner.decorator_list:
        if isinstance(item, ast.Call) and any(keyword.arg in {"init", "kw_only"} for keyword in item.keywords):
            return False
        decorators.add(_dataclass_qualified_name(item.func if isinstance(item, ast.Call) else item, context))
    if (
        "dataclasses.dataclass" not in decorators
        or decorators - {"dataclasses.dataclass", *_FINAL_DECORATORS}
        or not {"__getattribute__", "__setattr__", "__new__", "__init__", "__post_init__"}.isdisjoint(bindings)
        or len(bindings.get(name, ())) != 1
    ):
        return False
    return _uses_default_factory(owner, name, context)


def _uses_default_factory(owner: ast.ClassDef, name: str, context: PythonFileContext) -> bool:
    required = 0
    for field in _dataclass_fields(owner):
        if isinstance(field.target, ast.Name) and field.target.id == name:
            if (
                not isinstance(field.value, ast.Call)
                or _keyword_value(field.value, "kw_only") is not None
                or _mutable_dataclass_factory(field.value, context) is None
            ):
                return False
            break
        if field.value is None and _outer_qualified_name(field.annotation, context) not in {
            None,
            "typing.ClassVar",
            "typing_extensions.ClassVar",
        }:
            required += 1
    else:
        return False
    for read in context.binding_inventory.reads.get(owner.name, ()):
        call = context.parents.get(read)
        if (
            not isinstance(call, ast.Call)
            or call.func is not read
            or call.keywords
            or len(call.args) > required
            or any(isinstance(arg, ast.Starred) for arg in call.args)
        ):
            return False
    return True


def _snapshot_field_uses(cls: ast.ClassDef, name: str, context: PythonFileContext) -> bool:
    if any(keyword.arg in {None, name} for keyword in context.nodes(ast.keyword)) or any(
        node.id == "setattr" for node in context.nodes(ast.Name)
    ):
        return False
    return all(
        field.attr not in {"setattr", "__setattr__"}
        and (field.attr != name or _snapshot_field_use(cls, field, context))
        for field in context.nodes(ast.Attribute)
    )


def _snapshot_field_use(cls: ast.ClassDef, field: ast.Attribute, context: PythonFileContext) -> bool:
    match context.parents.get(field):
        case ast.Attribute(attr=method) as reference:
            call = context.parents.get(reference)
            return (
                isinstance(call, ast.Call)
                and call.func is reference
                and (method in _IN_PLACE_METHODS or method in {"items", "keys", "values", "get", "count", "index"})
            )
        case ast.Call() as call:
            return call.func is field or _snapshot_argument(cls, field, call, context)
        case ast.AugAssign() | ast.Subscript(ctx=ast.Store() | ast.Del()):
            return True
        case ast.Assign(targets=[_], value=value) | ast.AnnAssign(value=value):
            return isinstance(value, ast.List | ast.Dict | ast.Set | ast.ListComp | ast.DictComp | ast.SetComp)
        case ast.If() | ast.BoolOp() | ast.UnaryOp() | ast.comprehension() | ast.For():
            return isinstance(field.ctx, ast.Load)
        case _:
            return False


def _snapshot_argument(cls: ast.ClassDef, field: ast.Attribute, call: ast.Call, context: PythonFileContext) -> bool:
    match call.func:
        case ast.Attribute(value=ast.Attribute(), attr="extend"):
            return True
        case ast.Name(id=callee):
            if callee in {cls.name, "len", "tuple", "list", "set", "frozenset", "dict"}:
                return True
        case _:
            return False
    match context.binding_inventory.bindings.get(context.tree, {}).get(callee):
        case (ast.FunctionDef(args=parameters) | ast.AsyncFunctionDef(args=parameters),):
            for arg, param in zip(call.args, (*parameters.posonlyargs, *parameters.args), strict=False):
                if arg is field and param.annotation is not None:
                    return _read_only_annotation_qname(param.annotation, context) in _IMMUTABLE_CONTAINERS
        case _:
            pass
    return False


def _mutating_functions(tree: ast.Module) -> dict[str, tuple[Sequence[str], frozenset[str]]]:
    functions: dict[str, tuple[Sequence[str], frozenset[str]]] = {}
    ambiguous: set[str] = set()
    for statement in tree.body:
        if not isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        if statement.name in functions or statement.name in ambiguous:
            ambiguous.add(statement.name)
            functions.pop(statement.name, None)
            continue
        positional = [argument.arg for argument in (*statement.args.posonlyargs, *statement.args.args)]
        parameters = {*positional, *(argument.arg for argument in statement.args.kwonlyargs)}
        if mutated := _in_place_mutated_names(statement, parameters):
            functions[statement.name] = (positional, mutated)
    return functions


def _in_place_mutated_names(function: ast.FunctionDef | ast.AsyncFunctionDef, parameters: set[str]) -> frozenset[str]:
    mutated: set[str] = set()
    rebound: set[str] = set()
    for node in walk_ast(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method)) if method in _IN_PLACE_METHODS:
                mutated.add(name)
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Store() | ast.Del()):
                mutated.add(name)
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                rebound.add(name)
            case _:
                continue
    return frozenset((mutated & parameters) - rebound)


def _attributes_passed_to_mutated_parameters(
    signature: tuple[Sequence[str], frozenset[str]], args: Sequence[ast.expr], keywords: Sequence[ast.keyword]
) -> set[str]:
    positional, mutated = signature
    names: set[str] = set()
    for parameter, argument in zip(positional, args, strict=False):
        if isinstance(argument, ast.Starred):
            break
        if parameter in mutated and isinstance(argument, ast.Attribute):
            names.add(argument.attr)
    for keyword in keywords:
        if keyword.arg in mutated and isinstance(keyword.value, ast.Attribute):
            names.add(keyword.value.attr)
    return names


def _generic_type_aliases(tree: ast.Module) -> dict[str, ast.expr]:
    candidates: dict[str, ast.expr] = {}
    ambiguous: set[str] = set()
    for statement in tree.body:
        match statement:
            case ast.TypeAlias(name=ast.Name(id=alias), value=alias_value, type_params=params) if params:
                if alias in candidates:
                    ambiguous.add(alias)
                else:
                    candidates[alias] = alias_value
            case _:
                continue
    if not candidates:
        return {}
    rebound = module_rebindings(tree)
    return {name: expr for name, expr in candidates.items() if name not in ambiguous and name not in rebound}


def _is_frozen_pydantic(
    cls: ast.ClassDef,
    models: Mapping[str, ModelClass],
    module_configs: Mapping[str, ast.expr],
) -> bool:
    model = models.get(cls.name)
    if model is None or model.node is not cls:
        return False
    seen: set[str] = set()
    pending = [cls]
    while pending:
        current = pending.pop()
        if current.name in seen:
            continue
        seen.add(current.name)
        if (own_setting := _own_pydantic_frozen_setting(current, module_configs)) is not None:
            return own_setting
        for written_base in reversed(current.bases):
            base_name = _base_name(written_base)
            if base_name is not None and base_name in models:
                pending.append(models[base_name].node)
    return False


def _own_pydantic_frozen_setting(
    cls: ast.ClassDef,
    module_configs: Mapping[str, ast.expr],
) -> bool | None:
    for keyword in cls.keywords:
        if keyword.arg == "frozen":
            return _bool_literal(keyword.value)
    for statement in cls.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="model_config")], value=assigned)
                | ast.AnnAssign(target=ast.Name(id="model_config"), value=ast.expr() as assigned)
            ):
                if (setting := _config_frozen_setting(assigned, module_configs)) is not None:
                    return setting
            case ast.ClassDef(name="Config", body=config_body):
                if (setting := _inner_config_frozen_setting(config_body)) is not None:
                    return setting
            case _:
                continue
    return None


def _inner_config_frozen_setting(body: Sequence[ast.stmt]) -> bool | None:
    for statement in body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id="frozen")], value=value)
                | ast.AnnAssign(target=ast.Name(id="frozen"), value=ast.expr() as value)
            ):
                if (flag := _bool_literal(value)) is not None:
                    return flag
            case _:
                continue
    return None


def _frozen_dataclasses(
    classes: Sequence[ast.ClassDef],
    context: PythonFileContext,
    module_configs: Mapping[str, ast.expr],
) -> frozenset[ast.ClassDef]:
    frozen_names: set[str] = set()
    frozen_nodes: set[ast.ClassDef] = set()
    for node in classes:
        explicit = _dataclass_frozen_setting(node, context, module_configs)
        if explicit is True or (
            explicit is None
            and _is_dataclass(node, context)
            and any(_base_name(base) in frozen_names for base in node.bases)
        ):
            frozen_nodes.add(node)
            frozen_names.add(node.name)
    return frozenset(frozen_nodes)


def _dataclass_frozen_setting(
    cls: ast.ClassDef,
    context: PythonFileContext,
    module_configs: Mapping[str, ast.expr],
) -> bool | None:
    for decorator in cls.decorator_list:
        if not isinstance(decorator, ast.Call) or not context.module_imports.resolves(
            decorator.func, sources=_DATACLASS_SOURCES, symbol="dataclass"
        ):
            continue
        for keyword in decorator.keywords:
            if keyword.arg == "frozen" and (flag := _bool_literal(keyword.value)) is not None:
                return flag
            if (
                keyword.arg == "config"
                and (setting := _config_frozen_setting(keyword.value, module_configs)) is not None
            ):
                return setting
    return None


def _is_dataclass(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    for decorator in cls.decorator_list:
        match decorator:
            case ast.Call(func=target):
                pass
            case target:
                pass
        if context.module_imports.resolves(target, sources=_DATACLASS_SOURCES, symbol="dataclass"):
            return True
    return False


def _config_frozen_setting(
    expr: ast.expr,
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str] = frozenset(),
) -> bool | None:
    match expr:
        case ast.Name(id=name):
            if name in seen or name not in module_configs:
                return None
            return _config_frozen_setting(module_configs[name], module_configs, seen | {name})
        case ast.Call(func=func, keywords=keywords) if terminal_name(func) in _CONFIG_FACTORIES:
            return _call_frozen_setting(keywords, module_configs, seen)
        case ast.BinOp(left=left, op=ast.BitOr(), right=right):
            right_val = _config_frozen_setting(right, module_configs, seen)
            return right_val if right_val is not None else _config_frozen_setting(left, module_configs, seen)
        case ast.Dict(keys=keys, values=values):
            return _dict_frozen_setting(keys, values, module_configs, seen)
        case _:
            return None


def _call_frozen_setting(
    keywords: Sequence[ast.keyword],
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool | None:
    result: bool | None = None
    for keyword in keywords:
        if keyword.arg is None:
            if (spread_val := _config_frozen_setting(keyword.value, module_configs, seen)) is not None:
                result = spread_val
        elif keyword.arg == "frozen":
            result = _bool_literal(keyword.value)
    return result


def _dict_frozen_setting(
    keys: Sequence[ast.expr | None],
    values: Sequence[ast.expr],
    module_configs: Mapping[str, ast.expr],
    seen: frozenset[str],
) -> bool | None:
    result: bool | None = None
    for key, value in zip(keys, values, strict=True):
        match key:
            case ast.Constant(value="frozen"):
                result = _bool_literal(value)
            case None:
                if (spread_val := _config_frozen_setting(value, module_configs, seen)) is not None:
                    result = spread_val
            case _:
                continue
    return result


def _bool_literal(node: ast.expr) -> bool | None:
    match node:
        case ast.Constant(value=bool() as flag):
            return flag
        case _:
            return None


def _base_name(written_base: ast.expr) -> str | None:
    match written_base:
        case ast.Subscript(value=ast.Name(id=name)) | ast.Name(id=name):
            return name
        case _:
            return None


def _class_findings(
    cls: ast.ClassDef,
    *,
    is_pydantic_frozen: bool,
    is_named_tuple: bool,
    mutations: _AttributeMutations,
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    code: str,
) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    if is_pydantic_frozen:
        fields = list(field_statements(cls))
        if (root_finding := _root_model_finding(cls, fields, context, generic_aliases, code)) is not None:
            findings.append(root_finding)
    else:
        fields = _dataclass_fields(cls)
    for statement in fields:
        if not isinstance(statement.target, ast.Name) or context.suppressions.is_suppressed(statement.lineno, code):
            continue
        writes = mutations.get(statement.target.id, ())
        if writes and (
            any(not _unrelated_instance_field(field, context) for field in writes)
            or not _snapshot_record(cls, context)
            or not _snapshot_field_uses(cls, statement.target.id, context)
        ):
            continue
        diagnostic = _field_diagnostic(
            cls,
            statement,
            field_name=statement.target.id,
            severity=Severity.WARNING if writes else Severity.ERROR,
            is_pydantic_frozen=is_pydantic_frozen,
            is_named_tuple=is_named_tuple,
            context=context,
            generic_aliases=generic_aliases,
            code=code,
        )
        if diagnostic is not None:
            findings.append(diagnostic)
    return findings


def _field_diagnostic(
    cls: ast.ClassDef,
    statement: ast.AnnAssign,
    *,
    field_name: str,
    severity: DiagnosticSeverity,
    is_pydantic_frozen: bool,
    is_named_tuple: bool,
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    code: str,
) -> Diagnostic | None:
    factory_qname: str | None = None
    fix_source: ast.expr | None = None
    if (mutable_kind := _mutable_container_kind(statement.annotation, context, generic_aliases)) is not None:
        message = _message(
            cls.name,
            field_name,
            mutable_kind,
            is_pydantic=is_pydantic_frozen,
            is_named_tuple=is_named_tuple,
        )
    elif (
        not is_pydantic_frozen
        and not is_named_tuple
        and _has_generated_frozen_dataclass_init(cls, context)
        and (factory_qname := _mutable_dataclass_factory(statement.value, context)) is not None
        and (
            dataclass_msg := _mutable_dataclass_default_message(cls.name, field_name, statement, context, factory_qname)
        )
        is not None
    ):
        severity = Severity.WARNING
        message = dataclass_msg
        fix_source = statement.value
    elif (
        is_pydantic_frozen
        and _has_untransformed_pydantic_defaults(cls, context)
        and (pydantic_msg := _mutable_pydantic_default_message(cls.name, field_name, statement, context)) is not None
    ):
        severity = Severity.WARNING
        message = pydantic_msg
        fix_source = statement.value
    elif (nested_kind := _nested_mutable_container_kind(statement.annotation, context, generic_aliases)) is not None:
        severity = Severity.WARNING
        message = _nested_message(
            cls.name,
            field_name,
            nested_kind,
            is_pydantic=is_pydantic_frozen,
            is_named_tuple=is_named_tuple,
        )
    elif factory_qname is not None and _can_report_factory_alone(cls, field_name, statement.value, context):
        severity = Severity.WARNING
        factory_name = factory_qname.removeprefix("builtins.")
        message = (
            f"Frozen dataclass `{cls.name}` gives field `{field_name}` a mutable `{factory_name}` default. "
            "Choose an immutable default compatible with the field type, or revise the type too."
        )
    else:
        return None
    fixes: tuple[Fix, ...] = ()
    if (
        fix_source is not None
        and _nested_mutable_container_kind(statement.annotation, context, generic_aliases) is None
    ):
        fixes = immutable_default_fixes(fix_source, context)
    return Diagnostic(
        path=context.path,
        line=statement.lineno,
        col=statement.col_offset + 1,
        code=code,
        severity=severity,
        message=message,
        fixes=fixes,
    )


def _can_report_factory_alone(
    cls: ast.ClassDef, field_name: str, value: ast.expr | None, context: PythonFileContext
) -> bool:
    decorator = _sole_transforming_decorator(cls, context)
    if (
        not isinstance(decorator, ast.Call)
        or not isinstance(value, ast.Call)
        or (field_name.startswith("_") and not _uses_init(value))
    ):
        return False
    inventory = context.binding_inventory
    if (
        field_name in inventory.mutated
        or len(inventory.bindings.get(cls, {}).get(field_name, ())) != 1
        or (factory := _keyword_value(value, "default_factory")) is None
    ):
        return False
    roots = (expression_root(decorator.func), expression_root(value.func), expression_root(factory))
    private_prefixes = ("__", f"_{cls.name.lstrip('_')}__")
    if any(name is None or name.startswith(private_prefixes) for name in (field_name, *roots)):
        return False
    return ambiguous_import_names(context).isdisjoint(roots)


def _mutable_dataclass_factory(value: ast.expr | None, context: PythonFileContext) -> str | None:
    if not isinstance(value, ast.Call):
        return None
    factory = _keyword_value(value, "default_factory")
    if (
        factory is None
        or _dataclass_qualified_name(value.func, context) != "dataclasses.field"
        or (qualified := _dataclass_qualified_name(factory, context)) is None
    ):
        return None
    return qualified if qualified.removeprefix("builtins.") in _MUTABLE_DEFAULT_BUILTINS else None


def _mutable_dataclass_default_message(
    class_name: str, field_name: str, statement: ast.AnnAssign, context: PythonFileContext, factory_qname: str
) -> str | None:
    if (annotation_qname := _read_only_annotation_qname(statement.annotation, context)) is None:
        return None
    ann_short = annotation_qname.rsplit(".", 1)[-1]
    if annotation_qname in _READ_ONLY_MAPPINGS and factory_qname == "builtins.dict":
        return (
            f"Frozen dataclass `{class_name}` exposes a mutable `dict` through `Mapping` field "
            f"`{field_name}`. Use `default_factory=lambda: MappingProxyType({{}})` instead, unless the value is pickled, "
            "deep-copied, JSON-encoded or passed through `dataclasses.asdict`, which reject it."
        )
    if annotation_qname in _READ_ONLY_SEQUENCES and factory_qname == "builtins.list":
        return (
            f"Frozen dataclass `{class_name}` exposes a mutable `list` through `{ann_short}` field "
            f"`{field_name}`. Use an empty tuple default `()` instead."
        )
    if annotation_qname in _READ_ONLY_SETS and factory_qname == "builtins.set":
        return (
            f"Frozen dataclass `{class_name}` exposes a mutable `set` through `{ann_short}` field "
            f"`{field_name}`. Use `frozenset()` instead."
        )
    return None


def _has_untransformed_pydantic_defaults(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    bindings = context.binding_inventory.bindings.get(cls, {})
    if "__init__" in bindings or "model_post_init" in bindings:
        return False
    return not any(
        isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and bool(member.decorator_list)
        for member in cls.body
    )


def _mutable_pydantic_default_message(
    class_name: str, field_name: str, statement: ast.AnnAssign, context: PythonFileContext
) -> str | None:
    if (
        statement.value is None
        or (annotation_qname := _read_only_annotation_qname(statement.annotation, context)) is None
        or (default_kind := _pydantic_mutable_default_kind(statement.value, context)) is None
    ):
        return None
    ann_short = annotation_qname.rsplit(".", 1)[-1]
    if default_kind == "list" and annotation_qname in _READ_ONLY_SEQUENCES:
        return (
            f"Frozen model `{class_name}` exposes a mutable `list` default through `{ann_short}` field "
            f"`{field_name}`. Use an empty tuple default `()` instead."
        )
    if default_kind == "set" and annotation_qname in _READ_ONLY_SETS:
        return (
            f"Frozen model `{class_name}` exposes a mutable `set` default through `{ann_short}` field "
            f"`{field_name}`. Use `frozenset()` instead."
        )
    return None


type _MutableDefaultKind = Literal["list", "set"]


def _pydantic_mutable_default_kind(value: ast.expr, context: PythonFileContext) -> _MutableDefaultKind | None:
    match value:
        case ast.List():
            return "list"
        case ast.Set():
            return "set"
        case ast.Call():
            return _pydantic_call_mutable_default_kind(value, context)
        case _:
            return None


def _pydantic_call_mutable_default_kind(call: ast.Call, context: PythonFileContext) -> _MutableDefaultKind | None:
    callee = _dataclass_qualified_name(call.func, context)
    if callee == "builtins.list" and not call.args and not call.keywords:
        return "list"
    if callee == "builtins.set" and not call.args and not call.keywords:
        return "set"
    if callee not in _PYDANTIC_FIELD_NAMES:
        return None
    if (factory := _keyword_value(call, "default_factory")) is not None:
        return _factory_mutable_kind(_dataclass_qualified_name(factory, context))
    default_expr = call.args[0] if call.args else _keyword_value(call, "default")
    return _pydantic_mutable_default_kind(default_expr, context) if default_expr is not None else None


def _keyword_value(call: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in call.keywords if keyword.arg == name), None)


def _factory_mutable_kind(qualified_name: str | None) -> _MutableDefaultKind | None:
    match qualified_name:
        case "builtins.list":
            return "list"
        case "builtins.set":
            return "set"
        case _:
            return None


def _read_only_annotation_qname(annotation: ast.expr, context: PythonFileContext) -> str | None:
    if (parsed := AnnotationSemantics.parse(annotation)) is None:
        return None
    members = [
        member
        for member in context.annotation_semantics.transparent_members(parsed)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    if len(members) != 1:
        return None
    return _dataclass_qualified_name(members[0], context, annotation_source=annotation)


def _uses_init(call: ast.Call) -> bool:
    return not any(
        keyword.arg is None or (keyword.arg == "init" and _bool_literal(keyword.value) is not True)
        for keyword in call.keywords
    )


def _sole_transforming_decorator(cls: ast.ClassDef, context: PythonFileContext) -> ast.expr | None:
    transforming = [decorator for decorator in cls.decorator_list if not _is_final_decorator(decorator, context)]
    return transforming[0] if len(transforming) == 1 else None


def _is_final_decorator(decorator: ast.expr, context: PythonFileContext) -> bool:
    if _dataclass_qualified_name(decorator, context) not in _FINAL_DECORATORS:
        return False
    return expression_root(decorator) not in ambiguous_import_names(context)


def _has_generated_frozen_dataclass_init(cls: ast.ClassDef, context: PythonFileContext) -> bool:
    if cls.bases or cls.keywords:
        return False
    decorator = _sole_transforming_decorator(cls, context)
    if (
        not isinstance(decorator, ast.Call)
        or _dataclass_qualified_name(decorator.func, context) != "dataclasses.dataclass"
        or not _uses_init(decorator)
    ):
        return False
    bindings = context.binding_inventory.bindings.get(cls, {})
    return (
        any(keyword.arg == "frozen" and _bool_literal(keyword.value) is True for keyword in decorator.keywords)
        and "__init__" not in bindings
        and "__post_init__" not in bindings
    )


def _dataclass_qualified_name(
    node: ast.expr, context: PythonFileContext, *, annotation_source: ast.expr | None = None
) -> str | None:
    head = node.value if isinstance(node, ast.Subscript) else node
    if (name := root_name(head)) is None:
        return None
    inventory = context.binding_inventory
    if inventory.wildcard or name in inventory.mutated or name in inventory.external_bindings:
        return None
    scope = inventory.scope(annotation_source if annotation_source is not None else node)
    while scope is not None and scope is not context.tree:
        if name in inventory.bindings.get(scope, {}):
            return None
        scope = inventory.scope(scope)
    imports = context.module_imports if annotation_source is not None else context.imports
    if (
        isinstance(head, ast.Name)
        and name in _MUTABLE_DEFAULT_BUILTINS
        and imports.builtin_is_unshadowed(name)
        and name not in inventory.bindings.get(context.tree, {})
    ):
        return f"builtins.{name}"
    return imports.resolved_qualified_name(head)


def _root_model_finding(
    cls: ast.ClassDef,
    fields: Sequence[ast.AnnAssign],
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    code: str,
) -> Diagnostic | None:
    if any(isinstance(stmt.target, ast.Name) and stmt.target.id == "root" for stmt in fields):
        return None
    root_arg = _root_model_arg(cls, context)
    if (
        root_arg is None
        or (mutable_kind := _mutable_container_kind(root_arg, context, generic_aliases)) is None
        or context.suppressions.is_suppressed(cls.lineno, code)
        or context.suppressions.is_suppressed(root_arg.lineno, code)
        or open_root_model(cls, context)
    ):
        return None
    return Diagnostic(
        path=context.path,
        line=cls.lineno,
        col=cls.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=_message(cls.name, "root", mutable_kind, is_pydantic=True, is_named_tuple=False),
    )


def _root_model_arg(cls: ast.ClassDef, context: PythonFileContext) -> ast.expr | None:
    for written_base in cls.bases:
        match written_base:
            case ast.Subscript(value=base_expr, slice=root_arg) if context.module_imports.resolves(
                base_expr,
                sources=_ROOT_MODEL_SOURCES,
                symbol="RootModel",
            ):
                return root_arg
            case _:
                continue
    return None


def _dataclass_fields(cls: ast.ClassDef) -> list[ast.AnnAssign]:
    fields: list[ast.AnnAssign] = []
    for statement in cls.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name)):
                pass
            case _:
                continue
        if (
            (name.startswith("__") and name.endswith("__"))
            or is_classvar(statement.annotation)
            or (name.startswith("_") and _is_non_init_field(statement.value))
        ):
            continue
        match AnnotationSemantics.parse(statement.annotation):
            case ast.Subscript(value=head):
                pass
            case head:
                pass
        if head is not None and terminal_name(head) in _NON_DATACLASS_FIELDS:
            continue
        fields.append(statement)
    return fields


def _is_non_init_field(value: ast.expr | None) -> bool:
    call = field_call(value)
    if call is None:
        return False
    return any(keyword.arg == "init" and _bool_literal(keyword.value) is False for keyword in call.keywords)


def _mutable_container_kind(
    annotation: ast.expr,
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    *,
    seen_generic: frozenset[str] = frozenset(),
) -> _ContainerKind | None:
    for member in context.annotation_semantics.transparent_members(annotation):
        match member:
            case ast.Constant(value=None):
                continue
            case ast.Subscript(value=ast.Name(id=alias_name)) if (
                alias_name in generic_aliases and alias_name not in seen_generic
            ):
                if (
                    resolved := _mutable_container_kind(
                        generic_aliases[alias_name],
                        context,
                        generic_aliases,
                        seen_generic=seen_generic | {alias_name},
                    )
                ) is not None:
                    return resolved
                continue
            case _:
                pass
        qualified = _outer_qualified_name(member, context)
        if qualified in _MUTABLE_SEQUENCES:
            return _ContainerKind.SEQUENCE
        if qualified in _MUTABLE_MAPPINGS:
            return _ContainerKind.MAPPING
        if qualified in _MUTABLE_SETS:
            return _ContainerKind.SET
        if qualified in _MUTABLE_BYTE_SEQUENCES:
            return _ContainerKind.BYTE_SEQUENCE
    return None


def _nested_mutable_container_kind(
    annotation: ast.expr,
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    *,
    seen_generic: frozenset[str] = frozenset(),
    expanded: frozenset[str] = frozenset(),
) -> _ContainerKind | None:
    for member in context.annotation_semantics.transparent_members(annotation):
        if not isinstance(member, ast.Subscript) or (shape := ast.dump(member)) in expanded:
            continue
        if (
            isinstance(member.value, ast.Name)
            and member.value.id in generic_aliases
            and member.value.id not in seen_generic
        ):
            if (
                resolved := _nested_mutable_container_kind(
                    generic_aliases[member.value.id],
                    context,
                    generic_aliases,
                    seen_generic=seen_generic | {member.value.id},
                    expanded=expanded,
                )
            ) is not None:
                return resolved
            continue
        if _outer_qualified_name(member, context) not in _IMMUTABLE_CONTAINERS:
            continue
        if (
            found := _nested_slice_mutable_kind(
                member.slice, context, generic_aliases, seen_generic, expanded | {shape}
            )
        ) is not None:
            return found
    return None


def _nested_slice_mutable_kind(
    slice_node: ast.expr,
    context: PythonFileContext,
    generic_aliases: Mapping[str, ast.expr],
    seen_generic: frozenset[str],
    expanded: frozenset[str],
) -> _ContainerKind | None:
    args = slice_node.elts if isinstance(slice_node, ast.Tuple) else (slice_node,)
    for arg in args:
        if isinstance(arg, ast.Constant) and arg.value is Ellipsis:
            continue
        if (found := _mutable_container_kind(arg, context, generic_aliases, seen_generic=seen_generic)) is not None:
            return found
        nested = _nested_mutable_container_kind(
            arg, context, generic_aliases, seen_generic=seen_generic, expanded=expanded
        )
        if nested is not None:
            return nested
    return None


def _outer_qualified_name(node: ast.expr, context: PythonFileContext) -> str | None:
    match node:
        case ast.Subscript(value=base):
            pass
        case base:
            pass
    match base:
        case ast.Name(id=name) if context.module_imports.builtin_is_unshadowed(name):
            return f"builtins.{name}"
        case _:
            return context.module_imports.resolved_qualified_name(base)


@final
@dataclass(frozen=True, slots=True)
class _ContainerGuidance:
    replacement: str
    note: str
    container: str


def _nested_message(
    class_name: str, field_name: str, kind: _ContainerKind, *, is_pydantic: bool, is_named_tuple: bool
) -> str:
    guidance = _container_guidance(kind, is_pydantic=is_pydantic)
    if is_named_tuple:
        return (
            f"NamedTuple `{class_name}` declares field `{field_name}` with a nested {guidance.container}; "
            f"the outer container only prevents rebinding its slots, not in-place mutation of nested elements. "
            f"Prefer {guidance.replacement}."
        )
    return (
        f"Frozen model `{class_name}` declares field `{field_name}` with a nested {guidance.container}; "
        f"`frozen=True` does not prevent in-place mutation of nested elements. Prefer {guidance.replacement}.{guidance.note}"
    )


def _container_guidance(kind: _ContainerKind, *, is_pydantic: bool) -> _ContainerGuidance:
    match kind:
        case _ContainerKind.SEQUENCE:
            note = (
                " Pydantic v2 serializes `tuple[T, ...]` identically to `list[T]` as a JSON array; on a strict model "
                "validated from Python lists (request bodies, database rows) use `Sequence[T]`, because strict mode "
                "rejects a list for `tuple[T, ...]`."
                if is_pydantic
                else ""
            )
            return _ContainerGuidance(
                replacement="`tuple[T, ...]` (or `Sequence[T]`)", note=note, container="mutable sequence"
            )
        case _ContainerKind.SET:
            note = " Pydantic v2 serializes `frozenset[T]` as a unique-items JSON array." if is_pydantic else ""
            return _ContainerGuidance(replacement="`frozenset[T]`", note=note, container="mutable set")
        case _ContainerKind.MAPPING:
            replacement = "`Mapping[K, V]`" if is_pydantic else "`Mapping[K, V]` (or `MappingProxyType[K, V]`)"
            note = (
                " Pydantic v2 validates and serializes `Mapping[K, V]` as a JSON object while preventing static mutation."
                if is_pydantic
                else ""
            )
            return _ContainerGuidance(replacement=replacement, note=note, container="mutable mapping")
        case _ContainerKind.BYTE_SEQUENCE:
            return _ContainerGuidance(replacement="`bytes`", note="", container="mutable byte sequence")


def _message(class_name: str, field_name: str, kind: _ContainerKind, *, is_pydantic: bool, is_named_tuple: bool) -> str:
    guidance = _container_guidance(kind, is_pydantic=is_pydantic)
    if is_named_tuple:
        return (
            f"NamedTuple `{class_name}` declares {guidance.container} field `{field_name}`; the tuple only prevents "
            f"rebinding the field, not in-place mutation, and the mutable value makes the record unhashable. "
            f"Prefer {guidance.replacement}."
        )
    return (
        f"Frozen model `{class_name}` declares {guidance.container} field `{field_name}`; "
        f"`frozen=True` only prevents attribute rebinding, not in-place mutation. Prefer {guidance.replacement}.{guidance.note}"
    )
