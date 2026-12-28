import ast
from collections import defaultdict
from dataclasses import dataclass, replace
from enum import StrEnum
from io import StringIO
import re
import tokenize
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._abc_import_edit import missing_abc_import
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._checker_only_names import TYPE_CHECKING_NAMES, cannot_be_evaluated, is_unshadowed
from sarj_python_lint.rules._class_uses import ClassUses
from sarj_python_lint.rules._namespace_access import names_can_be_rebound
from sarj_python_lint.rules._nullable_outcome import nullable_annotation
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._pydantic_strictness import single_non_none
from sarj_python_lint.rules._runtime_abc_import import move_to_runtime
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules.no_erased_enum_argument import (
    _ArgumentResolver,  # pyright: ignore[reportPrivateUsage] -- reuse the first-party call slot resolver.
    _Slot,  # pyright: ignore[reportPrivateUsage] -- same slot record.
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
    from sarj_python_lint.rules._enum_resolver import ResolvedClass
    from sarj_python_lint.rules._project_index import ProjectIndexSet
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


class _ReadOnlyType(StrEnum):
    SEQUENCE = "Sequence"
    MAPPING = "Mapping"
    COLLECTION = "Collection"


@dataclass(frozen=True, slots=True)
class _ContainerAnnotation:
    kind: _ReadOnlyType
    head: ast.expr


@dataclass(frozen=True, slots=True)
class _Candidate:
    parameter: ast.arg
    kind: _ReadOnlyType
    head: ast.expr


@dataclass(frozen=True, slots=True)
class _FindingTarget:
    function: ast.FunctionDef | ast.AsyncFunctionDef
    candidate: _Candidate


@dataclass(frozen=True, slots=True)
class _HeadImport:
    root: ast.Name | None
    alias: ast.alias | None


@dataclass(frozen=True, slots=True)
class _EligibleFix:
    target: _FindingTarget
    head_import: _HeadImport
    import_edits: tuple[TextEdit, ...] | None


_READ_ONLY_TYPE: Final[Mapping[str, _ReadOnlyType]] = {
    "builtins.list": _ReadOnlyType.SEQUENCE,
    "typing.List": _ReadOnlyType.SEQUENCE,
    "builtins.dict": _ReadOnlyType.MAPPING,
    "typing.Dict": _ReadOnlyType.MAPPING,
    "builtins.set": _ReadOnlyType.COLLECTION,
    "typing.Set": _ReadOnlyType.COLLECTION,
}
_READ_METHODS: Final[Mapping[_ReadOnlyType, frozenset[str]]] = {
    _ReadOnlyType.SEQUENCE: frozenset({"count", "index"}),
    _ReadOnlyType.MAPPING: frozenset({"get", "items", "keys", "values"}),
    _ReadOnlyType.COLLECTION: frozenset(),
}
_MAPPING_VIEWS: Final = frozenset({"items", "keys", "values"})
_FIRST_ARG_READING_CALLS: Final = frozenset(
    {
        "builtins.all",
        "builtins.any",
        "builtins.bool",
        "builtins.dict",
        "builtins.enumerate",
        "builtins.frozenset",
        "builtins.len",
        "builtins.list",
        "builtins.set",
        "builtins.sorted",
        "builtins.sum",
        "builtins.tuple",
        "collections.Counter",
        "itertools.chain.from_iterable",
        "math.fsum",
        "math.prod",
        *(
            f"itertools.{name}"
            for name in (
                "accumulate",
                "batched",
                "combinations",
                "combinations_with_replacement",
                "cycle",
                "groupby",
                "islice",
                "pairwise",
                "permutations",
            )
        ),
        *(
            f"statistics.{name}"
            for name in (
                "fmean",
                "geometric_mean",
                "harmonic_mean",
                "mean",
                "median",
                "median_grouped",
                "median_high",
                "median_low",
                "mode",
                "multimode",
                "pstdev",
                "pvariance",
                "quantiles",
                "stdev",
                "variance",
            )
        ),
    }
)
_SECOND_ARG_READING_CALLS: Final = frozenset(
    {
        "builtins.filter",
        "heapq.nlargest",
        "heapq.nsmallest",
        "itertools.dropwhile",
        "itertools.filterfalse",
        "itertools.starmap",
        "itertools.takewhile",
    }
)
_ALL_ARGS_READING_CALLS: Final = frozenset(
    {"builtins.zip", "itertools.chain", "itertools.product", "itertools.zip_longest"}
)
_FIRST_ARG_SEQUENCE_CALLS: Final = frozenset(
    {
        "bisect.bisect",
        "bisect.bisect_left",
        "bisect.bisect_right",
        "builtins.reversed",
        "random.choice",
        "random.sample",
    }
)
_SINGLE_ARG_READING_CALLS: Final = frozenset({"builtins.iter", "builtins.max", "builtins.min"})
_SET_READ_METHODS: Final = frozenset(
    {"difference", "intersection", "isdisjoint", "issubset", "issuperset", "symmetric_difference", "union"}
)
_SET_BUILTINS: Final = ("frozenset", "set")
_SET_TYPES: Final = frozenset(
    f"{module}.{name}"
    for module, names in (
        ("collections.abc", ("MutableSet", "Set")),
        ("typing", ("AbstractSet", "FrozenSet", "MutableSet", "Set")),
        ("typing_extensions", ("AbstractSet", "FrozenSet", "MutableSet", "Set")),
    )
    for name in names
)
_SIGNATURE_KEEPING_DECORATORS: Final = frozenset(
    {
        "builtins.classmethod",
        "builtins.staticmethod",
        "typing.final",
        "typing.override",
        "typing_extensions.final",
        "typing_extensions.override",
    }
)
_SLOT_KEEPING_DECORATORS: Final = _SIGNATURE_KEEPING_DECORATORS | {"abc.abstractmethod"}
_CLASS_CONSTANTS: Final = frozenset(
    {"typing.ClassVar", "typing.Final", "typing_extensions.ClassVar", "typing_extensions.Final"}
)
_PROTOCOLS: Final = frozenset({"typing.Protocol", "typing_extensions.Protocol"})
_OPTIONAL: Final = frozenset({"typing.Optional", "typing_extensions.Optional"})
_UNION: Final = frozenset({"typing.Union", "typing_extensions.Union"})
_ANNOTATED: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_LAZY_ANNOTATIONS: Final = (3, 14)
_CONSTRUCTOR: Final = "__init__"
_FIRST_ARGUMENT: Final = ""
_PLAIN_CALLERS: Final = frozenset(
    {
        ("asyncio.to_thread", _FIRST_ARGUMENT),
        ("functools.reduce", _FIRST_ARGUMENT),
        ("itertools.starmap", _FIRST_ARGUMENT),
        ("json.load", "object_pairs_hook"),
        ("json.loads", "object_pairs_hook"),
        ("threading.Thread", "target"),
    }
)
_PLAIN_BUILTIN_CALLERS: Final = frozenset(
    {("filter", _FIRST_ARGUMENT), ("map", _FIRST_ARGUMENT), ("max", "key"), ("min", "key"), ("sorted", "key")}
)
_VALIDATORS: Final = frozenset(
    f"{module}.{name}Validator"
    for module in ("pydantic", "pydantic.functional_validators")
    for name in ("After", "Before", "Plain", "Wrap")
)
_PLAIN_CALLER_NAMES: Final = frozenset(name.rpartition(".")[2] for name, _ in _PLAIN_CALLERS)
_FINAL_DECORATORS: Final = frozenset({"typing.final", "typing_extensions.final"})
_ABC_MODULES: Final = frozenset({"collections.abc", "typing"})
_BUILTIN_CONTAINERS: Final = frozenset({"list", "dict", "set"})
_BARE_GENERICS: Final = frozenset(
    {"dict", "frozenset", "list", "set", "tuple", "Dict", "FrozenSet", "List", "Set", "Tuple"}
)
_REFLECTION_NAMES: Final = frozenset({"__annotations__", "get_type_hints", "get_annotations"})
_REFLECTION_QUALIFIED: Final = frozenset(
    {
        "annotationlib.get_annotations",
        "inspect.get_annotations",
        "inspect.signature",
        "typing.get_type_hints",
        "typing_extensions.get_type_hints",
    }
)
_READ_ONLY_SLOTS: Final[Mapping[_ReadOnlyType, frozenset[str]]] = {
    kind: frozenset(
        f"{module}.{name}"
        for module in ("collections.abc", "typing", "typing_extensions")
        for name in ("Collection", "Iterable", kind.value)
    )
    for kind in _ReadOnlyType
}
_AST_NULLABLE_FIELDS: Final[Mapping[str, frozenset[str]]] = {
    "ast.AnnAssign": frozenset({"value"}),
    "ast.Assert": frozenset({"msg"}),
    "ast.AsyncFunctionDef": frozenset({"returns"}),
    "ast.ExceptHandler": frozenset({"name", "type"}),
    "ast.FunctionDef": frozenset({"returns"}),
    "ast.ImportFrom": frozenset({"module"}),
    "ast.MatchAs": frozenset({"name", "pattern"}),
    "ast.MatchMapping": frozenset({"rest"}),
    "ast.MatchStar": frozenset({"name"}),
    "ast.Raise": frozenset({"cause", "exc"}),
    "ast.Return": frozenset({"value"}),
    "ast.Slice": frozenset({"lower", "step", "upper"}),
    "ast.Yield": frozenset({"value"}),
    "ast.alias": frozenset({"asname"}),
    "ast.arg": frozenset({"annotation"}),
    "ast.arguments": frozenset({"kwarg", "vararg"}),
    "ast.keyword": frozenset({"arg"}),
    "ast.match_case": frozenset({"guard"}),
    "ast.withitem": frozenset({"optional_vars"}),
}

_MAX_REFERENCE: Final = 8
_MAX_CHAIN: Final = 16

_BAD = """\
def last_caller_turn(turns: list[str]) -> str | None:
    return turns[-1] if turns else None
"""
_GOOD = """\
from collections.abc import Sequence


def last_caller_turn(turns: Sequence[str]) -> str | None:
    return turns[-1] if turns else None
"""
_BOUND_BAD = """\
from collections.abc import Sequence


def first_caller_turn(turns: list[str] | None) -> str | None:
    return turns[0] if turns else None
"""
_BOUND_GOOD = """\
from collections.abc import Sequence


def first_caller_turn(turns: Sequence[str] | None) -> str | None:
    return turns[0] if turns else None
"""


@final
class PreferReadOnlyContainerParameter(ProjectRule):
    id = "prefer-read-only-container-parameter"
    code = "SARJ738"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Annotate a list, dict or set parameter that the function only reads as Sequence, Mapping or Collection.",
        rationale=(
            "A `list`, `dict` or `set` parameter tells callers the function may change the container they pass and "
            "lets a later edit append to, update or clear it without any type error. When the body only reads it, "
            "`Sequence`, `Mapping` or `Collection` states that contract: the type checker rejects writes and callers "
            "can pass tuples, read-only mappings or frozensets without copying."
        ),
        remediation=(
            "Annotate the parameter `Sequence[T]`, `Mapping[K, V]` or `Collection[T]` from `collections.abc`. Keep "
            "the concrete type when the function needs the mutable API or passes the container to code that does."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "Reports a parameter annotated `list[...]`, `dict[...]` or `set[...]` (or `typing.List`/`Dict`/`Set`, "
                "optionally `| None` or `Optional[...]`) in production code when every load of it in the function, "
                "nested scopes included, is a read: iteration, an index or slice that is itself only read, a "
                "membership or identity test, truthiness, `*`/`**` unpacking, a read-only method "
                "(`get`/`items`/`keys`/`values`, except a view passed directly to `reversed`, "
                "`index`/`count`), an argument to a reading builtin (`bool`, `len`, `sorted`, `any`, `tuple`, ...) or to "
                "`str.join`, an argument to a reading standard-library call (`dict.fromkeys`, `collections.Counter`, "
                "most `itertools` functions, `math.fsum`, `math.prod`, `heapq.nlargest`, `heapq.nsmallest`, "
                "`statistics` summary functions, and for a `Sequence` `bisect.bisect`/`bisect_left`/`bisect_right`, "
                "`random.choice`, `random.choices` and "
                "`random.sample`), tuple unpacking (`first, second = items`), the subject of a `match` whose cases are "
                "sequence or mapping patterns followed by `case _`, an argument to a read-only set method "
                "(`isdisjoint`, `issubset`, `issuperset`, `union`, `intersection`, `difference`, `symmetric_difference`) "
                "called on a known set, or an argument to a "
                "source-resolved first-party function whose matching parameter accepts the suggested interface or is "
                "itself a parameter of the same container kind that this rule reports. That check is transitive, so "
                "a whole forwarding chain is reported in one run, and recursion without writes counts as a read. A "
                "set is known when it is a set literal or comprehension, a `set(...)`/`frozenset(...)` call, a set "
                "operator whose left side is known, or a name or attribute declared as `set`, `frozenset` or "
                "`AbstractSet` (`| None` allowed) or assigned once from a known set; mutating methods such as "
                "`update` keep the rule silent. The builtin `reversed` requires the suggested interface to be "
                "`Sequence`."
            ),
            (
                "Forwarding counts as a read only for an undecorated module-level function in the same module or "
                "imported from first-party source, a class constructor with an undecorated `__init__`, a method "
                "called as `self.method(...)` inside its own class, or a method called on a receiver whose annotation or "
                "constructor names a first-party class that defines it with a matching parameter that already accepts "
                "the suggested interface. Only `@final`, `@override` and "
                "`@abstractmethod` are allowed on such a method."
            ),
            (
                "Any other use keeps the rule silent: passing it to any other function, comparing it in a many-argument `max` or `min`, passing it as the `start` of `sum` or the sentinel of two-argument `iter`, reversing a mapping view, returning or storing it, "
                "equality tests (a tuple never equals a list), formatting it, rebinding it, or an unused parameter. "
                "Functions with other decorators (routes, validators, tool registrations that read annotations), "
                "Protocol members, stubs, and parameters with a non-None default are skipped."
            ),
            (
                "A membership test that narrows a nullable left operand also keeps it silent, because the type "
                "checker narrows `x in container` from `T | None` to `T` only for a concrete `dict` or `set`. It "
                "counts when no earlier `and`/`or` operand already checks the same name or attribute for `None` "
                "(`x is not None`, `isinstance(x, ...)`, `x`, `not x`) and the function uses it again outside a "
                "comparison or truth test. The operand "
                "counts as nullable when it is a name annotated, assigned or walrus-bound with `None` in its type "
                "(a `None` constant or branch, one-argument `.get(...)`, or a same-module function returning "
                "`... | None`), or an attribute declared `| None` on a source-resolved class (also for a loop "
                "variable over a `Sequence[Model]`-style parameter) or on a standard-library `ast` node."
            ),
            (
                "A subclass override that needs the mutable type is not seen; widening the base parameter then "
                "makes the type checker report that override. Tests, test support and generated files are not "
                "reported."
            ),
            (
                "The safe autofix replaces only the container head (`list` to `Sequence`, `dict` to `Mapping`, "
                "`set` to `Collection`). It uses the target ABC when it is already imported at module level from "
                "`collections.abc` or `typing` (or under `TYPE_CHECKING` when `from __future__ import annotations` "
                "is present, or when the project requires Python 3.14 for a private or nested function, or one with a "
                "parameter without a default whose plain type (no `Annotated`) only the checker imports, because its annotations cannot be "
                "evaluated today either; never for a function given to a pydantic validator) and unshadowed in the "
                "function scope and PEP 695 type "
                "parameters. When the module neither binds nor reads that name, it adds a runtime import from "
                "`collections.abc`, also to a module that has no import and starts with a function, a class or a "
                "docstring; it bails out when a comment sits in a "
                "multi-line `collections.abc` import or directly above the only place for the new line. It applies "
                "only to functions and methods that their module only calls, never passes as a value (a use in another "
                "module is not seen), except to callers that read no annotations: `map`, `filter`, `functools.reduce`, "
                "`itertools.starmap`, the `key` of `sorted`, `max` and `min`, `asyncio.to_thread`, "
                "`threading.Thread(target=...)`, `object_pairs_hook` of `json` and the pydantic validator markers: module-level functions, functions nested directly in a function, "
                "`@staticmethod` methods, private methods, or methods on `@final`, private, or non-subclassed "
                "classes. When one file is fixed, Git is searched once for the public classes and their methods. A public "
                "class is changed only when it has no decorator but the standard `dataclass`, when its base classes are "
                "`ABC`, `Protocol`, `Generic`, `object`, pydantic's `BaseModel` or first-party classes that hook into nothing "
                "(a constructor is changed only when its class has no decorator, no model base and no first-party base), when "
                "every file that names it only calls it, annotates with it or checks a type, and when no file uses the "
                "method as a value. `set` becomes `Collection` only when no file of the "
                "checkout uses the function, or the class of a constructor, as a value, because FastAPI rejects a `Collection` "
                "parameter of a dependency when the app starts. A private name counts there only when another file imports it or reads it from something other than `self` or `cls`, so `Depends(self._load)` on an inherited method is not seen. Code that receives an object and reads its methods by a computed name is not seen. The fixer bails out when replacing an imported container would leave an unused "
                "import, when the container is forwarded to a parameter that this run leaves mutable, when a class in the module overrides the method, when a type argument "
                "is a bare `dict` or `list`, when `__annotations__`, `get_type_hints`, `get_annotations`, or `inspect.signature` is "
                "referenced in the module, or when comments appear inside the container head span."
            ),
        ),
        examples={
            "read-only-list-parameter": RuleExample(
                title="A list parameter is only indexed and tested",
                outcome=ExampleOutcome.MATCH,
                files={"turns.py": _BAD},
                focus_path="turns.py",
                expected_count=1,
                public=True,
            ),
            "bound-sequence-import": RuleExample(
                scenario="bound-sequence-import",
                title="A list parameter is only read while Sequence is already imported",
                outcome=ExampleOutcome.MATCH,
                files={"turns.py": _BOUND_BAD},
                focus_path="turns.py",
                expected_count=1,
                public=True,
                fixed_files={"turns.py": _BOUND_GOOD},
            ),
            "bound-sequence-fixed": RuleExample(
                scenario="bound-sequence-import",
                title="The parameter uses the already-imported Sequence",
                outcome=ExampleOutcome.NO_MATCH,
                files={"turns.py": _BOUND_GOOD},
                focus_path="turns.py",
                expected_count=0,
                public=True,
            ),
            "sequence-parameter": RuleExample(
                title="The parameter is declared as a read-only Sequence",
                outcome=ExampleOutcome.NO_MATCH,
                files={"turns.py": _GOOD},
                focus_path="turns.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if not _reported_file(context):
            return []
        chain = _Chain()
        reader = chain.reader(context)
        targets = [
            _FindingTarget(function, candidate)
            for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
            if _reported_function(function, reader)
            for candidate in _container_parameters(function, reader.names)
            if _reported_parameter(candidate.parameter, context) and chain.only_read(function, candidate, reader)
        ]
        if not targets:
            return []
        planned = _AutofixPlanner(context, reader.names, targets, chain).fixes()
        return [
            Diagnostic(
                path=context.path,
                line=target.candidate.parameter.lineno,
                col=target.candidate.parameter.col_offset + 1,
                code=self.code,
                severity=Severity.ERROR,
                message=(
                    f"`{target.function.name}` only reads `{target.candidate.parameter.arg}`; annotate it "
                    f"`{target.candidate.kind}[...]` instead of a mutable container so the type checker rejects "
                    f"writes and callers can pass any {target.candidate.kind.lower()}."
                ),
                fixes=planned.get(target, ()),
            )
            for target in targets
        ]


def _reported_file(context: PythonFileContext) -> bool:
    return not (
        context.tree is None
        or context.generated
        or context.path.suffix == ".pyi"
        or is_test_path(context.path)
        or is_test_support_path(context.path)
    )


def _reported_function(function: ast.FunctionDef | ast.AsyncFunctionDef, reader: _Reader) -> bool:
    return (
        _plain_body(function)
        and not _protocol_member(function, reader.parents, reader.names)
        and all(_keeps_signature(item, reader.names) for item in function.decorator_list)
    )


def _reported_parameter(parameter: ast.arg, context: PythonFileContext) -> bool:
    return not context.suppressions.is_suppressed(parameter.lineno, PreferReadOnlyContainerParameter.code)


@final
class _Chain:
    def __init__(self) -> None:
        self._readers: dict[PythonFileContext, _Reader | None] = {}
        self._known: dict[ast.arg, bool] = {}
        self._stack: list[ast.arg] = []
        self._lows: list[int] = []
        self._forwards: dict[ast.arg, set[ast.arg]] = defaultdict(set)

    def mutable_receivers(self, parameter: ast.arg) -> AbstractSet[ast.arg]:
        return self._forwards.get(parameter, frozenset())

    def reader(self, context: PythonFileContext) -> _Reader:
        reader = _Reader(context, RuntimeNames(context), self)
        self._readers[context] = reader
        return reader

    def forwarded(self, slot: _Slot, kind: _ReadOnlyType) -> bool:
        function = slot.declaration
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) or function.decorator_list:
            return False
        context = slot.facts.context
        if context not in self._readers:
            self._readers[context] = self.reader(context) if _reported_file(context) else None
        reader = self._readers[context]
        if reader is None or not _reported_function(function, reader):
            return False
        for candidate in _container_parameters(function, reader.names):
            if (
                candidate.parameter.arg == slot.name
                and candidate.kind is kind
                and _reported_parameter(candidate.parameter, context)
                and self.only_read(function, candidate, reader)
            ):
                if self._stack:
                    self._forwards[self._stack[-1]].add(candidate.parameter)
                return True
        return False

    def only_read(
        self, function: ast.FunctionDef | ast.AsyncFunctionDef, candidate: _Candidate, reader: _Reader
    ) -> bool:
        key = candidate.parameter
        if (known := self._known.get(key)) is not None:
            return known
        if key in self._stack:
            self._lows[-1] = min(self._lows[-1], self._stack.index(key))
            return True
        if len(self._stack) >= _MAX_CHAIN:
            return False
        self._stack.append(key)
        self._lows.append(len(self._stack) - 1)
        try:
            result = _only_read(function, candidate.parameter.arg, candidate.kind, reader)
        finally:
            self._stack.pop()
            low = self._lows.pop()
        if low >= len(self._stack) or not result:
            self._known[key] = result
        elif self._lows:
            self._lows[-1] = min(self._lows[-1], low)
        return result


@final
class _Reader:
    def __init__(self, context: PythonFileContext, names: RuntimeNames, chain: _Chain) -> None:
        self.parents = context.parents
        self.names = names
        self._context = context
        self._chain = chain
        self._resolver: _ArgumentResolver | None = None

    def forwarded(self, call: ast.Call, value: ast.expr, kind: _ReadOnlyType) -> bool:
        resolver = self._resolve()
        if resolver is None:
            return False
        return any(
            found.value is value and (_read_only_slot(found.slot, kind) or self._chain.forwarded(found.slot, kind))
            for found in resolver.slots(call)
        ) or any(found.value is value and _read_only_slot(found.slot, kind) for found in resolver.receiver_slots(call))

    def set_valued(self, node: ast.expr, depth: int = 0) -> bool:
        if depth >= _MAX_REFERENCE:
            return False
        match node:
            case ast.Set() | ast.SetComp():
                return True
            case ast.BinOp(op=ast.BitOr() | ast.BitAnd() | ast.BitXor() | ast.Sub(), left=left):
                return self.set_valued(left, depth + 1)
            case ast.Call(func=ast.Name(id=builtin) as callee) if builtin in _SET_BUILTINS:
                return self.names.builtin(callee)
            case ast.Name() | ast.Attribute():
                pass
            case _:
                return False
        resolver = self._resolve()
        if resolver is not None and (declared := resolver.declared(node)) is not None and _set_annotation(*declared):
            return True
        match self._bindings(node):
            case [ast.Name() as binding]:
                statement = self.parents.get(binding)
                return (
                    isinstance(statement, ast.Assign | ast.AnnAssign)
                    and statement.value is not None
                    and self.set_valued(statement.value, depth + 1)
                )
            case _:
                return False

    def narrows_nullable(self, compare: ast.Compare, node: ast.expr) -> bool:
        operands = [compare.left, *compare.comparators]
        for index, (operand, operator) in enumerate(zip(compare.comparators, compare.ops, strict=True)):
            if operand is not node or not isinstance(operator, ast.In | ast.NotIn):
                continue
            tested = operands[index]
            reference = tested.target if isinstance(tested, ast.NamedExpr) else tested
            if self._nullable(tested) and not self._guarded(compare, reference) and self._reused(compare, reference):
                return True
        return False

    def _guarded(self, compare: ast.Compare, reference: ast.expr) -> bool:
        current: ast.AST = compare
        for _ in range(_MAX_REFERENCE):
            parent = self.parents.get(current)
            if not isinstance(parent, ast.BoolOp):
                return False
            for value in parent.values:
                if value is current:
                    break
                if _none_check(value, reference):
                    return True
            current = parent
        return False

    def _reused(self, compare: ast.Compare, reference: ast.expr) -> bool:
        function: ast.AST | None = compare
        while function is not None and not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            function = self.parents.get(function)
        return function is not None and any(
            isinstance(node, ast.Name | ast.Attribute)
            and isinstance(node.ctx, ast.Load)
            and _same_reference(node, reference)
            and not isinstance(self.parents.get(node), ast.Compare)
            and not _truth_test(node, self.parents)
            for node in walk_ast(function)
        )

    def _resolve(self) -> _ArgumentResolver | None:
        context = self._context
        if context.has_wildcard_import or context.dynamic_namespace:
            return None
        if self._resolver is None:
            self._resolver = _ArgumentResolver(context)
        return self._resolver

    def _nullable(self, value: ast.expr) -> bool:
        match value:
            case ast.NamedExpr(value=assigned):
                return self._nullable_value(assigned)
            case ast.Name():
                return any(self._nullable_binding(binding) for binding in self._bindings(value))
            case ast.Attribute(value=receiver, attr=field):
                return self._nullable_field(receiver, field)
            case _:
                return False

    def _nullable_binding(self, binding: ast.AST) -> bool:
        resolver = self._resolve()
        match binding, self.parents.get(binding):
            case ast.arg(annotation=ast.expr() as annotation), _ if resolver is not None:
                return nullable_annotation(annotation, resolver.local)
            case ast.Name(), ast.AnnAssign(target=target, annotation=annotation) if (
                target is binding and resolver is not None
            ):
                return nullable_annotation(annotation, resolver.local)
            case ast.Name(), ast.Assign(targets=[target], value=assigned) | ast.NamedExpr(
                target=target, value=assigned
            ) if target is binding:
                return self._nullable_value(assigned)
            case _:
                return False

    def _nullable_value(self, value: ast.expr) -> bool:
        resolver = self._resolve()
        call = value.value if isinstance(value, ast.Await) else value
        match call:
            case ast.Constant(value=None):
                return True
            case ast.IfExp(body=body, orelse=orelse):
                return any(isinstance(branch, ast.Constant) and branch.value is None for branch in (body, orelse))
            case ast.Call(func=ast.Attribute(attr="get"), args=[_], keywords=[]):
                return True
            case ast.Call(func=ast.Name() as callee) if resolver is not None:
                match self._bindings(callee):
                    case [
                        ast.FunctionDef(returns=ast.expr() as returns)
                        | ast.AsyncFunctionDef(returns=ast.expr() as returns)
                    ]:
                        return nullable_annotation(returns, resolver.local)
                    case _:
                        return False
            case _:
                return False

    def _nullable_field(self, receiver: ast.expr, field: str) -> bool:
        if (resolver := self._resolve()) is None:
            return False
        declared = self._declared_class(receiver, resolver.local)
        if declared is not None and field in _AST_NULLABLE_FIELDS.get(declared, frozenset()):
            return True
        model = resolver.value_type(receiver) or self._element_class(receiver, resolver)
        if model is None:
            return False
        return any(
            isinstance(statement, ast.AnnAssign)
            and isinstance(statement.target, ast.Name)
            and statement.target.id == field
            and nullable_annotation(statement.annotation, model.facts)
            for statement in model.node.body
        )

    def _declared_class(self, receiver: ast.expr, facts: AnnotationOrigins) -> str | None:
        if (annotation := self._declared(receiver)) is None:
            return None
        members = [
            member
            for member in self._context.annotation_semantics.transparent_members(annotation)
            if not (isinstance(member, ast.Constant) and member.value is None)
        ]
        return facts.qualified(members[0], annotation) if len(members) == 1 else None

    def _declared(self, receiver: ast.expr) -> ast.expr | None:
        match self._bindings(receiver):
            case [binding]:
                pass
            case _:
                return None
        match binding, self.parents.get(binding):
            case ast.arg(annotation=ast.expr() as annotation), _:
                return annotation
            case ast.Name(), ast.AnnAssign(target=target, annotation=annotation) if target is binding:
                return annotation
            case _:
                return None

    def _bindings(self, node: ast.expr) -> Sequence[ast.AST]:
        if not isinstance(node, ast.Name):
            return ()
        provenance = self._context.static_resource_provenance
        scope = provenance.scope(node)
        while scope is not None:
            if found := provenance.bindings.get(scope, {}).get(node.id):
                return found
            scope = provenance.scope(scope)
        return ()

    def _element_class(self, receiver: ast.expr, resolver: _ArgumentResolver) -> ResolvedClass | None:
        match self._bindings(receiver):
            case [binding]:
                pass
            case _:
                return None
        loop = self.parents.get(binding)
        if not isinstance(loop, ast.For | ast.AsyncFor | ast.comprehension) or loop.target is not binding:
            return None
        iterable = self._declared(loop.iter)
        if not isinstance(iterable, ast.Subscript) or isinstance(iterable.slice, ast.Tuple):
            return None
        return resolver.reference(iterable.slice, resolver.local, iterable)


def _read_only_slot(slot: _Slot, kind: _ReadOnlyType) -> bool:
    declaration = slot.declaration
    if not isinstance(declaration, ast.FunctionDef | ast.AsyncFunctionDef) or not all(
        slot.facts.qualified(decorator, decorator) in _SLOT_KEEPING_DECORATORS
        for decorator in declaration.decorator_list
    ):
        return False
    annotation = _unwrap_slot_annotation(slot.annotation, slot.facts, slot.annotation)
    if annotation is None:
        return False
    head = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    return slot.facts.qualified(head, slot.annotation) in _READ_ONLY_SLOTS[kind]


def _unwrap_slot_annotation(annotation: ast.expr, facts: AnnotationOrigins, at: ast.expr) -> ast.expr | None:
    current = annotation
    for _ in range(_MAX_REFERENCE):
        match current:
            case (
                ast.BinOp(op=ast.BitOr(), left=member, right=ast.Constant(value=None))
                | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=member)
            ):
                current = member
            case ast.Subscript(value=head, slice=inner):
                qualified = facts.qualified(head, at)
                if qualified in _OPTIONAL:
                    current = inner
                elif qualified in _ANNOTATED:
                    current = inner.elts[0] if isinstance(inner, ast.Tuple) and inner.elts else inner
                elif qualified in _UNION:
                    if (single := single_non_none(inner)) is None:
                        return None
                    current = single
                else:
                    return current
            case _:
                return current
    return current


def _set_annotation(annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    members = [
        member
        for member in facts.context.annotation_semantics.transparent_members(annotation)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    match members:
        case [member]:
            head = member.value if isinstance(member, ast.Subscript) else member
            return any(facts.builtin(head, name, annotation) for name in _SET_BUILTINS) or (
                facts.qualified(head, annotation) in _SET_TYPES
            )
        case _:
            return False


def _none_check(value: ast.expr, reference: ast.expr) -> bool:
    match value:
        case (
            ast.UnaryOp(op=ast.Not(), operand=checked)
            | ast.Compare(left=checked, ops=[ast.Is() | ast.IsNot()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.Is() | ast.IsNot()], comparators=[checked])
        ):
            pass
        case ast.Call(func=ast.Name(id="isinstance"), args=[checked, _]):
            pass
        case _:
            checked = value
    if isinstance(checked, ast.NamedExpr):
        checked = checked.target
    return _same_reference(checked, reference)


def _same_reference(left: ast.expr, right: ast.expr) -> bool:
    for _ in range(_MAX_REFERENCE):
        match left, right:
            case ast.Name(id=left_name), ast.Name(id=right_name):
                return left_name == right_name
            case ast.Attribute(value=left_value, attr=left_attr), ast.Attribute(value=right_value, attr=right_attr) if (
                left_attr == right_attr
            ):
                left, right = left_value, right_value
            case _:
                return False
    return False


def _keeps_signature(
    decorator: ast.expr, names: RuntimeNames, allowed: frozenset[str] = _SIGNATURE_KEEPING_DECORATORS
) -> bool:
    if isinstance(decorator, ast.Name) and names.builtin(decorator):
        return f"builtins.{decorator.id}" in allowed
    return names.qualified(decorator) in allowed


def _plain_body(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        not isinstance(statement, ast.Pass | ast.Raise)
        and not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
        for statement in function.body
    )


def _protocol_member(
    function: ast.FunctionDef | ast.AsyncFunctionDef, parents: Mapping[ast.AST, ast.AST], names: RuntimeNames
) -> bool:
    owner = parents.get(function)
    if not isinstance(owner, ast.ClassDef):
        return False
    return any(
        names.qualified(base.value if isinstance(base, ast.Subscript) else base) in _PROTOCOLS for base in owner.bases
    )


def _container_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames) -> list[_Candidate]:
    arguments = function.args
    positional = [*arguments.posonlyargs, *arguments.args]
    defaults = {
        parameter.arg: value
        for parameter, value in (
            *zip(positional[len(positional) - len(arguments.defaults) :], arguments.defaults, strict=True),
            *zip(arguments.kwonlyargs, arguments.kw_defaults, strict=True),
        )
        if value is not None
    }
    found: list[_Candidate] = []
    for parameter in (*positional, *arguments.kwonlyargs):
        default = defaults.get(parameter.arg)
        if default is not None and not (isinstance(default, ast.Constant) and default.value is None):
            continue
        parsed = _container_annotation(parameter.annotation, names) if parameter.annotation is not None else None
        if parsed is not None:
            found.append(_Candidate(parameter, parsed.kind, parsed.head))
    return found


def _container_annotation(annotation: ast.expr, names: RuntimeNames) -> _ContainerAnnotation | None:
    match annotation:
        case (
            ast.BinOp(op=ast.BitOr(), left=left, right=ast.Constant(value=None))
            | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=left)
        ):
            return _container_annotation(left, names)
        case ast.Subscript(value=head, slice=inner) if names.qualified(head) in _OPTIONAL:
            return _container_annotation(inner, names)
        case ast.Subscript(value=head, slice=inner) if names.qualified(head) in _UNION:
            single = single_non_none(inner)
            return None if single is None else _container_annotation(single, names)
        case ast.Subscript(value=head):
            qualified = names.qualified(head)
            kind = None if qualified is None else _READ_ONLY_TYPE.get(qualified)
            return None if kind is None else _ContainerAnnotation(kind, head)
        case _:
            return None


def _only_read(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    name: str,
    kind: _ReadOnlyType,
    reader: _Reader,
) -> bool:
    loads = 0
    for node in walk_ast(function):
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() if node is not function and _binds(
                node.args, name
            ):
                return False
            case ast.Global(names=declared) | ast.Nonlocal(names=declared) if name in declared:
                return False
            case ast.Name(id=found, ctx=ast.Load()) if found == name:
                if not _read(node, kind, reader):
                    return False
                loads += 1
            case ast.Name(id=found) if found == name:
                return False
            case _:
                pass
    return loads > 0


def _binds(arguments: ast.arguments, name: str) -> bool:
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return any(parameter is not None and parameter.arg == name for parameter in every)


def _read(node: ast.expr, kind: _ReadOnlyType, reader: _Reader) -> bool:
    parent = reader.parents.get(node)
    match parent:
        case ast.Attribute(value=value) if value is node:
            return _read_method(parent, kind, reader)
        case ast.Subscript(value=value, slice=index, ctx=ast.Load()) if value is node:
            return not isinstance(index, ast.Slice) or _read(parent, kind, reader)
        case (
            ast.For(iter=iterable)
            | ast.AsyncFor(iter=iterable)
            | ast.comprehension(iter=iterable)
            | ast.YieldFrom(value=iterable)
        ) if iterable is node:
            return True
        case ast.Compare():
            return _membership_or_identity(node, parent) and not reader.narrows_nullable(parent, node)
        case ast.Call(args=arguments) if any(argument is node for argument in arguments):
            return _reading_call(parent, node, kind, reader)
        case ast.Starred() | ast.keyword(arg=None):
            return True
        case ast.Assign(targets=targets):
            return all(isinstance(target, ast.Tuple | ast.List) for target in targets)
        case ast.Match(cases=cases):
            return _destructures(cases)
        case ast.keyword():
            call = reader.parents.get(parent)
            return isinstance(call, ast.Call) and reader.forwarded(call, node, kind)
        case ast.Dict(keys=keys, values=values):
            return any(key is None and value is node for key, value in zip(keys, values, strict=True))
        case _:
            return _truth_test(node, reader.parents)


def _destructures(cases: Sequence[ast.match_case]) -> bool:
    match cases:
        case [*shapes, ast.match_case(pattern=ast.MatchAs(pattern=None, name=None), guard=None)]:
            return all(_container_shape(case.pattern) for case in shapes)
        case _:
            return False


def _container_shape(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchOr(patterns=alternatives):
            return all(_container_shape(alternative) for alternative in alternatives)
        case _:
            return isinstance(pattern, ast.MatchSequence | ast.MatchMapping)


def _read_method(attribute: ast.Attribute, kind: _ReadOnlyType, reader: _Reader) -> bool:
    call = reader.parents.get(attribute)
    if not (attribute.attr in _READ_METHODS[kind] and isinstance(call, ast.Call) and call.func is attribute):
        return False
    if kind is _ReadOnlyType.MAPPING and attribute.attr in _MAPPING_VIEWS:
        return not _is_reversed_call(reader.parents.get(call), call, reader.names)
    return True


def _is_reversed_call(parent: ast.AST | None, value: ast.expr, names: RuntimeNames) -> bool:
    if not isinstance(parent, ast.Call) or not any(argument is value for argument in parent.args):
        return False
    callee = parent.func
    if isinstance(callee, ast.Name) and names.builtin(callee):
        return callee.id == "reversed"
    return names.qualified(callee) == "builtins.reversed"


def _membership_or_identity(node: ast.expr, compare: ast.Compare) -> bool:
    if compare.left is node:
        return isinstance(compare.ops[0], ast.Is | ast.IsNot)
    for index, operand in enumerate(compare.comparators):
        if operand is node:
            return isinstance(compare.ops[index], ast.In | ast.NotIn | ast.Is | ast.IsNot) and (
                index + 1 == len(compare.ops) or isinstance(compare.ops[index + 1], ast.Is | ast.IsNot)
            )
    return False


def _reading_call(call: ast.Call, value: ast.expr, kind: _ReadOnlyType, reader: _Reader) -> bool:
    names = reader.names
    callee = call.func
    match callee:
        case ast.Name(id=builtin) if names.builtin(callee):
            qualified = f"builtins.{builtin}"
        case ast.Attribute(value=ast.Constant(value=str()), attr="join"):
            return bool(call.args) and call.args[0] is value
        case ast.Attribute(value=receiver, attr=method) if method in _SET_READ_METHODS and reader.set_valued(receiver):
            return True
        case ast.Attribute(value=ast.Name(id="dict") as builtin_dict, attr="fromkeys") if names.builtin(builtin_dict):
            return bool(call.args) and call.args[0] is value
        case _:
            qualified = names.qualified(callee)
    if qualified is not None and _stdlib_reading_slot(qualified, call, value, kind):
        return True
    return reader.forwarded(call, value, kind)


def _stdlib_reading_slot(qualified: str, call: ast.Call, value: ast.expr, kind: _ReadOnlyType) -> bool:
    if qualified in _SINGLE_ARG_READING_CALLS:
        return len(call.args) == 1 and call.args[0] is value
    if qualified in _FIRST_ARG_READING_CALLS:
        return bool(call.args) and call.args[0] is value
    if qualified in _SECOND_ARG_READING_CALLS:
        return len(call.args) > 1 and call.args[1] is value
    if qualified == "builtins.map":
        return any(argument is value for argument in call.args[1:])
    if qualified in _ALL_ARGS_READING_CALLS:
        return True
    if qualified in _FIRST_ARG_SEQUENCE_CALLS:
        return kind is _ReadOnlyType.SEQUENCE and bool(call.args) and call.args[0] is value
    if qualified == "random.choices":
        return kind is _ReadOnlyType.SEQUENCE and any(argument is value for argument in call.args[:2])
    return False


def _truth_test(node: ast.AST, parents: Mapping[ast.AST, ast.AST]) -> bool:
    parent = parents.get(node)
    match parent:
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            return test is node
        case ast.UnaryOp(op=ast.Not()):
            return True
        case ast.BoolOp():
            return _truth_test(parent, parents)
        case ast.comprehension(ifs=conditions):
            return any(condition is node for condition in conditions)
        case _:
            return False


@final
class _AutofixPlanner:
    def __init__(
        self,
        context: PythonFileContext,
        names: RuntimeNames,
        targets: Sequence[_FindingTarget],
        chain: _Chain,
    ) -> None:
        self._chain = chain
        self._context = context
        self._names = names
        self._targets = targets
        self._tree = context.tree
        self._comments: tuple[tokenize.TokenInfo, ...] | None = None
        self._lines: tuple[str, ...] | None = None
        self._lazy = False
        self._uses = ClassUses(
            context,
            [target.function for target in targets],
            [
                self._name_as_value(target.function)
                for target in targets
                if target.candidate.kind is _ReadOnlyType.COLLECTION
                and not _is_dunder(self._name_as_value(target.function))
            ],
        )

    def fixes(self) -> Mapping[_FindingTarget, tuple[Fix, ...]]:
        tree = self._tree
        if (
            tree is None
            or _rebinds_names(self._context)
            or self._context.has_wildcard_import
            or _has_annotation_reflection(self._context, self._names)
        ):
            return {}
        has_future = _has_future_annotations(tree)
        self._lazy = not has_future and self._context.session.python_target.has_declared_minimum(
            self._context.path, _LAZY_ANNOTATIONS
        )
        local_bases = _local_base_names(tree)
        provenance = self._context.resource_provenance
        eligible = [
            _EligibleFix(target, head_import, import_edits)
            for target in self._targets
            if (import_edits := self._import_edits(target, tree, has_future=has_future)) is not None
            or self._may_move_import(target, tree)
            if (head_import := self._eligible_head_import(target, local_bases, provenance)) is not None
        ]
        eligible = self._with_moved_imports(self._consistent(eligible, provenance), tree, provenance)
        if not eligible:
            return {}
        digest = python_source_hash(self._context.source)
        planned: dict[_FindingTarget, tuple[Fix, ...]] = {}
        for item in eligible:
            head = item.target.candidate.head
            if head.end_lineno is None or head.end_col_offset is None:
                continue
            kind = item.target.candidate.kind
            edit = TextEdit(head.lineno, head.col_offset + 1, head.end_lineno, head.end_col_offset + 1, kind.value)
            edits = (*(item.import_edits or ()), edit)
            planned[item.target] = (Fix(f"Use {kind.value}", AutofixPolicy.SAFE, digest, edits),)
        return planned

    def _may_move_import(self, target: _FindingTarget, tree: ast.Module) -> bool:
        name = target.candidate.kind.value
        return (
            target.candidate.kind is not _ReadOnlyType.COLLECTION
            and is_unshadowed(name, target.function, self._context, tree)
            and self._is_checker_import(name, tree)
            and not self._is_quoted(name)
            and not any(
                self._may_change_a_contract(read) for read in self._context.binding_inventory.reads.get(name, ())
            )
        )

    def _is_checker_import(self, name: str, tree: ast.Module) -> bool:
        bindings = self._context.binding_inventory.bindings.get(tree, {}).get(name, ())
        return bool(bindings) and all(
            _abc_import_binding(binding, name, self._context, self._names, tree) == "type_checking"
            for binding in bindings
        )

    def _may_change_a_contract(self, read: ast.expr) -> bool:
        node: ast.AST = read
        owner = self._context.parents.get(node)
        while owner is not None and not isinstance(owner, ast.stmt | ast.arguments):
            node, owner = owner, self._context.parents.get(owner)
        match owner:
            case ast.arguments():
                function = self._context.parents.get(owner)
            case ast.FunctionDef() | ast.AsyncFunctionDef() if node is owner.returns:
                function = owner
            case ast.AnnAssign() if node is owner.annotation:
                return isinstance(self._context.parents.get(owner), ast.ClassDef) and not self._is_class_constant(owner)
            case ast.TypeAlias():
                return True
            case _:
                return False
        return isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef) and not self._is_plainly_private(function)

    def _is_class_constant(self, field: ast.AnnAssign) -> bool:
        head = field.annotation.value if isinstance(field.annotation, ast.Subscript) else field.annotation
        return self._names.qualified(head) in _CLASS_CONSTANTS

    def _is_plainly_private(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        return (
            self._stays_private(function)
            and all(
                _keeps_signature(decorator, self._names, _SLOT_KEEPING_DECORATORS)
                for decorator in function.decorator_list
            )
            and _only_called(function.name, self._context)
            and not _passed_as_attribute(function.name, self._context)
        )

    def _is_quoted(self, name: str) -> bool:
        word = re.compile(rf"\b{name}\b")
        return any(
            isinstance(node.value, str)
            and word.search(node.value)
            and not isinstance(self._context.parents.get(node), ast.Expr)
            for node in self._context.nodes(ast.Constant)
        )

    def _with_moved_imports(
        self, eligible: Sequence[_EligibleFix], tree: ast.Module, provenance: ResourceProvenance
    ) -> list[_EligibleFix]:
        if all(item.import_edits is not None for item in eligible):
            return list(eligible)
        moved = {item.target.candidate.kind.value for item in eligible if item.import_edits is None}
        missing = {item.target.candidate.kind.value for item in eligible if item.import_edits}
        edits = move_to_runtime(moved, missing, self._context, before_line=self._first_owner_line(eligible, tree))
        if edits is None:
            return self._consistent([item for item in eligible if item.import_edits is not None], provenance)
        return [replace(item, import_edits=() if item.import_edits == () else edits) for item in eligible]

    def _first_owner_line(self, eligible: Sequence[_EligibleFix], tree: ast.Module) -> int:
        owners = [_top_level_statement(item.target.function, self._context, tree) for item in eligible]
        return min((owner.lineno for owner in owners if owner is not None), default=0)

    def _consistent(self, eligible: Sequence[_EligibleFix], provenance: ResourceProvenance) -> list[_EligibleFix]:
        current = list(eligible)
        while True:
            roots = frozenset(id(item.head_import.root) for item in current if item.head_import.root is not None)
            rewritten = frozenset(item.target.candidate.parameter for item in current)
            kept = [
                item
                for item in current
                if _retained_import_use(item.head_import, self._context, provenance, roots)
                and self._chain.mutable_receivers(item.target.candidate.parameter) <= rewritten
            ]
            if len(kept) == len(current):
                return kept
            current = kept

    def _eligible_head_import(
        self,
        target: _FindingTarget,
        local_bases: frozenset[str],
        provenance: ResourceProvenance,
    ) -> _HeadImport | None:
        head = target.candidate.head
        if (
            head.end_lineno is None
            or head.end_col_offset is None
            or self._has_head_comment(head)
            or _rejected_by_the_type_checker(target)
            or not self._allows_owner(target, local_bases)
        ):
            return None
        return _head_import_binding(head, self._context, self._names, provenance)

    def _allows_owner(self, target: _FindingTarget, local_bases: frozenset[str]) -> bool:
        return _allows_autofix_owner(target.function, self._context, self._names, local_bases, self._uses) and (
            target.candidate.kind is not _ReadOnlyType.COLLECTION or not self._may_be_a_dependency(target.function)
        )

    def _may_be_a_dependency(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        if isinstance(self._context.parents.get(function), ast.FunctionDef | ast.AsyncFunctionDef):
            return False
        name = self._name_as_value(function)
        if _is_dunder(name):
            return True
        is_judged_already = _is_private_name(function.name)
        return not ((is_judged_already or self._uses.is_never_a_value_here(name)) and self._uses.is_never_a_value(name))

    def _name_as_value(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
        owner = self._context.parents.get(function)
        return owner.name if isinstance(owner, ast.ClassDef) and function.name == _CONSTRUCTOR else function.name

    def _import_edits(
        self, target: _FindingTarget, tree: ast.Module, *, has_future: bool
    ) -> tuple[TextEdit, ...] | None:
        name = target.candidate.kind.value
        has_future = has_future or (self._lazy and self._never_evaluated(target.function))
        if _abc_available(name, target.function, self._context, self._names, tree, has_future=has_future):
            return ()
        owner = _top_level_statement(target.function, self._context, tree)
        edit = None if owner is None else missing_abc_import(name, self._context, before_line=owner.lineno)
        return None if edit is None else (edit,)

    def _never_evaluated(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        if _is_handed_to_a_validator(function.name, self._context):
            return False
        return (
            self._stays_private(function)
            or cannot_be_evaluated(function, self._context, self._names)
            or isinstance(self._context.parents.get(function), ast.FunctionDef | ast.AsyncFunctionDef)
        )

    def _stays_private(self, function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
        owner = self._context.parents.get(function)
        return _is_private_name(function.name) and (
            not isinstance(owner, ast.ClassDef) or self._uses.inherits_plainly(owner)
        )

    def _has_head_comment(self, head: ast.expr) -> bool:
        if head.end_lineno is None or head.end_col_offset is None or head.end_lineno == head.lineno:
            return False
        lines = self._source_lines()
        start = (head.lineno, head.col_offset)
        end = (head.end_lineno, head.end_col_offset)
        return any(
            start <= (token.start[0], len(lines[token.start[0] - 1][: token.start[1]].encode("utf-8"))) < end
            for token in self._comment_tokens()
        )

    def _source_lines(self) -> tuple[str, ...]:
        if self._lines is None:
            self._lines = tuple(StringIO(self._context.source, newline="").readlines())
        return self._lines

    def _comment_tokens(self) -> tuple[tokenize.TokenInfo, ...]:
        if self._comments is None:
            self._comments = tuple(
                token
                for token in tokenize.generate_tokens(StringIO(self._context.source, newline="").readline)
                if token.type == tokenize.COMMENT
            )
        return self._comments


def _rebinds_names(context: PythonFileContext) -> bool:
    return context.dynamic_namespace and names_can_be_rebound(context.nodes(ast.AST), context.imports, context.parents)


def _has_annotation_reflection(context: PythonFileContext, names: RuntimeNames) -> bool:
    return any(
        _is_annotation_reflection_node(node, names)
        for node in context.nodes(ast.Name, ast.Attribute, ast.Constant, ast.ImportFrom)
    )


def _is_annotation_reflection_node(
    node: ast.Name | ast.Attribute | ast.Constant | ast.ImportFrom, names: RuntimeNames
) -> bool:
    match node:
        case ast.Name(id=name):
            return name in _REFLECTION_NAMES or names.qualified(node) in _REFLECTION_QUALIFIED
        case ast.Attribute(attr=attr):
            if attr in _REFLECTION_NAMES or names.qualified(node) in _REFLECTION_QUALIFIED:
                return True
            return attr == "signature" and isinstance(node.value, ast.Name) and node.value.id == "inspect"
        case ast.Constant(value=str() as text):
            return text == "__annotations__"
        case ast.ImportFrom(level=0, module=module, names=aliases):
            return any(
                alias.name in _REFLECTION_NAMES or (module == "inspect" and alias.name == "signature")
                for alias in aliases
            )
        case _:
            return False


def _has_future_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(statement, ast.ImportFrom)
        and statement.level == 0
        and statement.module == "__future__"
        and any(alias.name == "annotations" for alias in statement.names)
        for statement in tree.body
    )


def _local_base_names(tree: ast.Module) -> frozenset[str]:
    names: set[str] = set()
    for node in walk_ast(tree):
        if not isinstance(node, ast.ClassDef):
            continue
        for base in node.bases:
            target = base.value if isinstance(base, ast.Subscript) else base
            match target:
                case ast.Name(id=base_name) | ast.Attribute(attr=base_name):
                    names.add(base_name)
                case _:
                    pass
    return frozenset(names)


def _allows_autofix_owner(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    names: RuntimeNames,
    local_bases: frozenset[str],
    uses: ClassUses,
) -> bool:
    owner = context.parents.get(function)
    if owner is context.tree or isinstance(owner, ast.FunctionDef | ast.AsyncFunctionDef):
        return _only_called(function.name, context)
    if (
        not isinstance(owner, ast.ClassDef)
        or not _only_called(function.name, context)
        or _passed_as_attribute(function.name, context)
        or _overridden_in_module(function.name, owner, context, local_bases)
    ):
        return False
    if any(_is_staticmethod_decorator(decorator, names) for decorator in function.decorator_list) or _is_private_name(
        function.name
    ):
        return True
    if owner.name in local_bases:
        return False
    if any(names.qualified(decorator) in _FINAL_DECORATORS for decorator in owner.decorator_list):
        return True
    project = context.session.project
    if _is_private_name(owner.name):
        return project is None or (
            context.parents.get(owner) is context.tree and _project_class_not_subclassed(context, project, owner.name)
        )
    if context.parents.get(owner) is not context.tree:
        return False
    if project is None:
        return uses.only_calls(owner, function.name)
    return _project_class_not_subclassed(context, project, owner.name)


def _is_handed_to_a_validator(name: str, context: PythonFileContext) -> bool:
    reads = (
        *context.binding_inventory.reads.get(name, ()),
        *(node for node in context.nodes(ast.Attribute) if node.attr == name),
    )
    return any(
        isinstance(call := context.parents.get(read), ast.Call)
        and call.func is not read
        and context.imports.resolved_qualified_name(call.func) in _VALIDATORS
        for read in reads
    )


def _only_called(name: str, context: PythonFileContext) -> bool:
    return all(
        (isinstance(call := context.parents.get(read), ast.Call) and call.func is read)
        or _handed_to_a_plain_caller(read, context)
        for read in context.binding_inventory.reads.get(name, ())
    )


def _handed_to_a_plain_caller(read: ast.expr, context: PythonFileContext) -> bool:
    match context.parents.get(read):
        case ast.keyword(arg=str(slot)) as keyword:
            call = context.parents.get(keyword)
        case ast.Call(args=[first, *_]) as call if first is read:
            slot = _FIRST_ARGUMENT
        case _:
            return False
    if not isinstance(call, ast.Call):
        return False
    if isinstance(call.func, ast.Name) and (call.func.id, slot) in _PLAIN_BUILTIN_CALLERS:
        return RuntimeNames(context).builtin(call.func)
    name = context.imports.resolved_qualified_name(call.func)
    return ((name, slot) in _PLAIN_CALLERS or (name in _VALIDATORS and slot in {_FIRST_ARGUMENT, "func"})) and (
        _is_the_module_import(call.func, context)
    )


def _is_the_module_import(function: ast.expr, context: PythonFileContext) -> bool:
    root = function.value if isinstance(function, ast.Attribute) else function
    if not isinstance(root, ast.Name):
        return False
    binding = context.resource_provenance.binding(root.id, root)
    return (
        isinstance(binding, ast.alias)
        and context.parents.get(context.parents[binding]) is context.tree
        and not any(
            node.attr in _PLAIN_CALLER_NAMES and not isinstance(node.ctx, ast.Load)
            for node in context.nodes(ast.Attribute)
        )
    )


def _passed_as_attribute(name: str, context: PythonFileContext) -> bool:
    return any(
        node.attr == name
        and isinstance(node.ctx, ast.Load)
        and not (isinstance(call := context.parents.get(node), ast.Call) and call.func is node)
        and not _handed_to_a_plain_caller(node, context)
        for node in context.nodes(ast.Attribute)
    )


def _overridden_in_module(
    name: str, owner: ast.ClassDef, context: PythonFileContext, local_bases: frozenset[str]
) -> bool:
    return owner.name in local_bases and any(
        isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == name
        for other in context.nodes(ast.ClassDef)
        if other is not owner
        for member in other.body
    )


def _rejected_by_the_type_checker(target: _FindingTarget) -> bool:
    return _has_bare_generic(target.candidate.parameter.annotation)


def _has_bare_generic(annotation: ast.expr | None) -> bool:
    if annotation is None:
        return False
    found = list(walk_ast(annotation))
    applied = {id(node.value) for node in found if isinstance(node, ast.Subscript)}
    return any(isinstance(node, ast.Name) and node.id in _BARE_GENERICS and id(node) not in applied for node in found)


def _is_staticmethod_decorator(decorator: ast.expr, names: RuntimeNames) -> bool:
    if isinstance(decorator, ast.Name) and names.builtin(decorator):
        return decorator.id == "staticmethod"
    return names.qualified(decorator) == "builtins.staticmethod"


def _is_private_name(name: str) -> bool:
    return name.startswith("_") and not _is_dunder(name)


def _is_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__")


def _project_class_not_subclassed(context: PythonFileContext, project: ProjectIndexSet, class_name: str) -> bool:
    unit = project.unit(context.path)
    if unit is None or unit.module is None or project.source_unit(unit.module) is not unit:
        return False
    return not project.may_be_subclassed(unit, class_name)


def _abc_available(
    abc_name: str,
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    names: RuntimeNames,
    tree: ast.Module,
    *,
    has_future: bool,
) -> bool:
    module_bindings = context.binding_inventory.bindings.get(tree, {}).get(abc_name, ())
    if not module_bindings or not is_unshadowed(abc_name, function, context, tree):
        return False
    earliest_runtime_line: int | None = None
    has_type_checking_import = False
    for binding in module_bindings:
        if (kind := _abc_import_binding(binding, abc_name, context, names, tree)) is None:
            return False
        statement = context.parents.get(binding)
        if not isinstance(statement, ast.ImportFrom):
            return False
        if kind == "runtime":
            earliest_runtime_line = (
                statement.lineno if earliest_runtime_line is None else min(earliest_runtime_line, statement.lineno)
            )
        else:
            has_type_checking_import = True
    if has_future:
        return earliest_runtime_line is not None or has_type_checking_import
    top_level = _top_level_statement(function, context, tree)
    return earliest_runtime_line is not None and top_level is not None and earliest_runtime_line < top_level.lineno


def _abc_import_binding(
    binding: ast.AST,
    abc_name: str,
    context: PythonFileContext,
    names: RuntimeNames,
    tree: ast.Module,
) -> Literal["runtime", "type_checking"] | None:
    if not isinstance(binding, ast.alias) or binding.name != abc_name or binding.asname not in {None, abc_name}:
        return None
    statement = context.parents.get(binding)
    if not isinstance(statement, ast.ImportFrom) or statement.level != 0 or statement.module not in _ABC_MODULES:
        return None
    owner = context.parents.get(statement)
    if owner is tree:
        return "runtime"
    if (
        isinstance(owner, ast.If)
        and context.parents.get(owner) is tree
        and statement in owner.body
        and names.qualified(owner.test) in TYPE_CHECKING_NAMES
    ):
        return "type_checking"
    return None


def _top_level_statement(node: ast.AST, context: PythonFileContext, tree: ast.Module) -> ast.stmt | None:
    current: ast.AST | None = node
    while current is not None:
        parent = context.parents.get(current)
        if parent is tree:
            return current if isinstance(current, ast.stmt) else None
        current = parent
    return None


def _head_import_binding(
    head: ast.expr,
    context: PythonFileContext,
    names: RuntimeNames,
    provenance: ResourceProvenance,
) -> _HeadImport | None:
    if isinstance(head, ast.Name) and head.id in _BUILTIN_CONTAINERS and names.builtin(head):
        return _HeadImport(root=None, alias=None)
    root: ast.expr = head
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name):
        return None
    binding = provenance.binding(root.id, root)
    if not isinstance(binding, ast.alias) or not isinstance(context.parents.get(binding), ast.Import | ast.ImportFrom):
        return None
    return _HeadImport(root=root, alias=binding)


def _retained_import_use(
    head_import: _HeadImport,
    context: PythonFileContext,
    provenance: ResourceProvenance,
    rewritten_roots: frozenset[int],
) -> bool:
    if head_import.root is None or head_import.alias is None:
        return True
    return any(
        id(read) not in rewritten_roots and provenance.binding(read.id, read) is head_import.alias
        for read in context.binding_inventory.reads.get(head_import.root.id, ())
    )
