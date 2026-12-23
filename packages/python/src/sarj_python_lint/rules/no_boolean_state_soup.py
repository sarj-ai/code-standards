import ast
from dataclasses import dataclass
from itertools import pairwise
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import argument_names
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._state_machine_ast import (
    base_name,
    dataclass_field_defaults,
    is_skipped_stateful_class,
    scope_expressions,
    scope_statements,
    self_writes,
    statement_blocks,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext


_MIN_MUTABLE_BOOLS = 3
_MIN_METHOD_BOOLS = 2
_MIN_GUARDING_METHODS = 2
_MAX_DISPLAYED_FLAGS = 4
_MIN_LATCHES = 2
_VISITOR_BASES = frozenset({"NodeVisitor", "NodeTransformer"})
_DYNAMIC_ATTRIBUTES = frozenset(
    {"__class__", "__dict__", "__getattr__", "__getattribute__", "__setattr__", "__delattr__"}
)

_MATCH = """\
class CuePlayback:
    def __init__(self) -> None:
        self._started = False
        self._cancelled = False
        self._released = False

    def mark_started(self) -> None:
        if not self._started and not self._cancelled:
            self._started = True

    def release(self) -> None:
        if not self._started and not self._released:
            self._released = True

    def stop(self) -> None:
        self._cancelled = True
        self.release()
"""

_NO_MATCH = """\
from dataclasses import dataclass, field
from typing import Literal, final


@final
@dataclass(frozen=True, slots=True)
class _Queued:
    kind: Literal["queued"] = field(init=False, default="queued")


@final
@dataclass(frozen=True, slots=True)
class _Started:
    kind: Literal["started"] = field(init=False, default="started")


@final
@dataclass(frozen=True, slots=True)
class _Cancelled:
    kind: Literal["cancelled"] = field(init=False, default="cancelled")


class CuePlayback:
    def __init__(self) -> None:
        self._state: _Queued | _Started | _Cancelled = _Queued()

    def mark_started(self) -> None:
        match self._state:
            case _Queued():
                self._state = _Started()
            case _Started() | _Cancelled():
                return
"""


class _SoupEvidence(NamedTuple):
    flags: tuple[str, ...]
    methods: tuple[str, ...]


@final
@dataclass(frozen=True, slots=True)
class _Trigger:
    line: int
    otherwise: bool = False


@final
@dataclass(frozen=True, slots=True)
class _Branch:
    body: Sequence[ast.stmt]
    trigger: _Trigger


class _LatchWrite(NamedTuple):
    attr: str
    value: ast.expr
    trigger: _Trigger


type _Method = ast.FunctionDef | ast.AsyncFunctionDef


@final
@dataclass(frozen=True, slots=True)
class _PairedFlags:
    done: str
    result: str


@final
@dataclass(frozen=True, slots=True)
class _PairedTransition:
    flags: _PairedFlags
    writer: str
    reader: str


@final
@dataclass(frozen=True, slots=True)
class _PrivateWrite:
    target: ast.Attribute
    value: ast.expr


@final
class NoBooleanStateSoup(Rule):
    id = "no-boolean-state-soup"
    code = "SARJ697"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Collapse correlated mutable lifecycle booleans into an explicit state enum or union.",
        rationale=(
            "A stateful class with three or more mutable boolean flags on `self` combined across multiple method "
            "guards creates 2^N representable combinations where most are illegal states. Every new transition has "
            "to update and check every flag consistently."
        ),
        remediation=(
            "Collapse the correlated lifecycle booleans into an explicit `StrEnum` phase or a single `self._state` "
            "union of `@final @dataclass(frozen=True, slots=True)` state variants and dispatch with exhaustive `match`."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Inspects stateful classes and non-frozen mutable `@dataclass` classes with mutating methods that do "
                "not inherit directly from `BaseModel`, `BaseSettings`, `TypedDict`, `NamedTuple`, `Enum`, `StrEnum`, "
                "`IntEnum`, or `Protocol`. Frozen dataclasses and methodless data records are skipped."
            ),
            "Requires at least three boolean attributes initialized to `True` or `False` in `__init__` or as mutable `@dataclass` field defaults that are each mutated in at least one method outside `__init__`, and at least two methods that inspect two or more of those mutable flags in `if`, conditional expression, or `and`/`or` guards. Immutable configuration and feature-flag classes are skipped.",
            "Also reports, at warning, two or more boolean attributes initialized to `False` that methods only ever set to `True`, each under a different `if` or `match` branch, when a method of the class or a same-module function holding an instance built by `Cls(...)` combines two of them in guards. Flags set together, reset to `False`, or read only one at a time, and `ast.NodeVisitor` fact collectors, are skipped.",
            "Reports a paired transition at warning when two private attributes start at `False` and one method always assigns them consecutively to `True` and a `bool` parameter. A separate method must read both attributes, including reads in an awaited `self.<condition>.wait_for` predicate. The check uses direct instance writes in ordinary classes with no bases or class decorators.",
            "Reports at most one diagnostic per class on the class definition line. Tests and generated files are skipped.",
        ),
        examples={
            "correlated-lifecycle-booleans": RuleExample(
                scenario="boolean-state-soup",
                title="Three mutable lifecycle booleans are combined across multiple method guards",
                outcome=ExampleOutcome.MATCH,
                files={"app/playback.py": _MATCH},
                focus_path="app/playback.py",
                expected_count=1,
                public=True,
            ),
            "explicit-state-variants": RuleExample(
                scenario="boolean-state-soup",
                title="One state union replaces correlated lifecycle flags",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/playback.py": _NO_MATCH},
                focus_path="app/playback.py",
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
        diagnostics: list[Diagnostic] = []
        for cls in context.nodes(ast.ClassDef):
            if context.suppressions.is_suppressed(cls.lineno, self.code):
                continue
            evidence = _class_evidence(cls)
            if evidence is None:
                latches = _latch_evidence(cls, context.tree)
                if latches is not None:
                    diagnostics.append(self._latch_diagnostic(context, cls, latches))
                elif (paired := _paired_transition(cls, context)) is not None:
                    diagnostics.append(self._paired_diagnostic(context, cls, paired))
                continue
            diagnostics.append(
                Diagnostic(
                    context.path,
                    cls.lineno,
                    cls.col_offset + 1,
                    self.code,
                    f"`{cls.name}` tracks {len(evidence.flags)} mutable boolean flags "
                    f"({_format_flags(evidence.flags)}) combined in guards across {len(evidence.methods)} methods. "
                    "Collapse correlated lifecycle booleans into an explicit state enum or a `self._state` union of "
                    "`@final @dataclass(frozen=True, slots=True)` variants.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics

    def _latch_diagnostic(self, context: PythonFileContext, cls: ast.ClassDef, evidence: _SoupEvidence) -> Diagnostic:
        return Diagnostic(
            context.path,
            cls.lineno,
            cls.col_offset + 1,
            self.code,
            f"`{cls.name}` latches {len(evidence.flags)} boolean flags ({_format_flags(evidence.flags)}) that are each "
            f"set to `True` on a different event and combined in guards in {_format_readers(evidence.methods)}. "
            "They record one forward lifecycle; replace them with a single phase field (a `Literal` or `StrEnum`) "
            "and dispatch on it with `match`.",
            severity=Severity.WARNING,
        )

    def _paired_diagnostic(
        self, context: PythonFileContext, cls: ast.ClassDef, evidence: _PairedTransition
    ) -> Diagnostic:
        flags = _format_flags((evidence.flags.done, evidence.flags.result))
        return Diagnostic(
            context.path,
            cls.lineno,
            cls.col_offset + 1,
            self.code,
            f"`{cls.name}` writes {flags} together in `{evidence.writer}`, "
            f"and `{evidence.reader}` reads both. The second flag can only be true after the first becomes true. "
            "Represent the three possible states with a single phase field (a `Literal` or `StrEnum`).",
            severity=Severity.WARNING,
        )


def _paired_transition(cls: ast.ClassDef, context: PythonFileContext) -> _PairedTransition | None:
    methods = _plain_instance_methods(cls)
    initializer = next((method for method in methods if method.name == "__init__"), None)
    if initializer is None:
        return None
    initial = _false_initializers(initializer)
    if len(initial) < _MIN_LATCHES or (writes := _class_flag_writes(cls, context.parents, initial)) is None:
        return None
    consumers = [method for method in methods if method.name != "__init__"]
    return _find_paired_transition(consumers, context, initial, writes)


def _plain_instance_methods(cls: ast.ClassDef) -> list[_Method]:
    if cls.bases or cls.keywords or cls.decorator_list:
        return []
    methods: list[_Method] = []
    for item in cls.body:
        match item:
            case ast.FunctionDef() | ast.AsyncFunctionDef() if _plain_instance_method(item):
                methods.append(item)
            case ast.Expr(value=ast.Constant()):
                pass
            case _:
                return []
    return methods


def _plain_instance_method(method: _Method) -> bool:
    positional = (*method.args.posonlyargs, *method.args.args)
    return (
        bool(positional)
        and positional[0].arg == "self"
        and method.name not in _DYNAMIC_ATTRIBUTES
        and all(isinstance(decorator, ast.Name) and decorator.id == "property" for decorator in method.decorator_list)
    )


def _false_initializers(initializer: _Method) -> dict[str, ast.Attribute]:
    initial: dict[str, ast.Attribute] = {}
    for statement in initializer.body:
        match _private_write(statement):
            case _PrivateWrite(target=target, value=ast.Constant(value=False)):
                initial[target.attr] = target
            case _:
                pass
    return initial


def _private_write(statement: ast.stmt) -> _PrivateWrite | None:
    match statement:
        case (
            ast.Assign(targets=[ast.Attribute(value=ast.Name(id="self")) as target], value=value)
            | ast.AnnAssign(target=ast.Attribute(value=ast.Name(id="self")) as target, value=ast.expr() as value)
        ) if target.attr.startswith("_") and not target.attr.startswith("__"):
            return _PrivateWrite(target, value)
        case _:
            return None


def _class_flag_writes(
    cls: ast.ClassDef, parents: Mapping[ast.AST, ast.AST], initial: Mapping[str, ast.Attribute]
) -> dict[str, set[ast.Attribute]] | None:
    writes: dict[str, set[ast.Attribute]] = {flag: set() for flag in initial}
    for node in walk_ast(cls):
        if _has_unknown_self_use(node, parents.get(node)):
            return None
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store | ast.Del) and node.attr in initial:
            writes[node.attr].add(node)
    return writes


def _has_unknown_self_use(node: ast.AST, parent: ast.AST | None) -> bool:
    if isinstance(node, ast.Name) and node.id == "self":
        return not isinstance(parent, ast.Attribute) or parent.value is not node or parent.attr in _DYNAMIC_ATTRIBUTES
    return not isinstance(node, ast.arg) and "self" in binding_names(node)


def _find_paired_transition(
    methods: Sequence[_Method],
    context: PythonFileContext,
    initial: Mapping[str, ast.Attribute],
    writes: Mapping[str, set[ast.Attribute]],
) -> _PairedTransition | None:
    for method in methods:
        for flags, paired_writes in _paired_writes(method, context).items():
            if not _writes_only_in_pair(flags, initial, writes, paired_writes):
                continue
            if (reader := _paired_reader(methods, method, flags)) is not None:
                return _PairedTransition(flags, method.name, reader)
    return None


def _writes_only_in_pair(
    flags: _PairedFlags,
    initial: Mapping[str, ast.Attribute],
    writes: Mapping[str, set[ast.Attribute]],
    paired_writes: set[ast.Attribute],
) -> bool:
    if flags.done == flags.result or flags.done not in initial or flags.result not in initial:
        return False
    return writes[flags.done] | writes[flags.result] == paired_writes | {initial[flags.done], initial[flags.result]}


def _paired_writes(method: _Method, context: PythonFileContext) -> dict[_PairedFlags, set[ast.Attribute]]:
    parameters = _stable_bool_parameters(method, context)
    if not parameters:
        return {}
    writes: dict[_PairedFlags, set[ast.Attribute]] = {}
    for block in statement_blocks(method.body):
        for first, second in pairwise(block):
            match _private_write(first), _private_write(second):
                case (
                    _PrivateWrite(target=done, value=ast.Constant(value=True)),
                    _PrivateWrite(target=result, value=ast.Name(id=name)),
                ) if name in parameters:
                    writes.setdefault(_PairedFlags(done.attr, result.attr), set()).update((done, result))
                case _:
                    pass
    return writes


def _stable_bool_parameters(method: _Method, context: PythonFileContext) -> set[str]:
    arguments = method.args
    parameters = {
        parameter.arg
        for parameter in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        if isinstance(parameter.annotation, ast.Name) and parameter.annotation.id == "bool" and parameter.arg != "self"
    }
    if not parameters or not context.imports.builtin_is_unshadowed("bool"):
        return set()
    parameters.difference_update(
        name for statement in method.body for node in walk_ast(statement) for name in binding_names(node)
    )
    return parameters


def _paired_reader(methods: Sequence[_Method], writer: _Method, flags: _PairedFlags) -> str | None:
    names = frozenset({flags.done, flags.result})
    return next((method.name for method in methods if method is not writer and _reads_pair(method.body, names)), None)


def _reads_pair(body: Sequence[ast.stmt], flags: frozenset[str]) -> bool:
    found: set[str] = set()
    for expression in scope_expressions(body):
        match expression:
            case ast.Attribute(value=ast.Name(id="self"), attr=attr, ctx=ast.Load()) if attr in flags:
                found.add(attr)
            case ast.Await(
                value=ast.Call(
                    func=ast.Attribute(value=ast.Attribute(value=ast.Name(id="self")), attr="wait_for"),
                    args=[ast.Lambda(args=args, body=predicate)],
                    keywords=[],
                )
            ) if not argument_names(args):
                found.update(_self_attrs_in(predicate, flags))
            case _:
                pass
    return found == flags


def _class_evidence(cls: ast.ClassDef) -> _SoupEvidence | None:
    if is_skipped_stateful_class(cls):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    init_bools = _init_bool_attrs(cls, methods)
    if len(init_bools) < _MIN_MUTABLE_BOOLS:
        return None
    non_init = [method for method in methods if method.name != "__init__"]
    mutated = _mutated_bool_attrs(non_init, init_bools)
    if len(mutated) < _MIN_MUTABLE_BOOLS:
        return None
    guarding_methods = tuple(method.name for method in non_init if _method_guards_multiple(method.body, mutated))
    if len(guarding_methods) < _MIN_GUARDING_METHODS:
        return None
    return _SoupEvidence(tuple(sorted(mutated)), guarding_methods)


def _latch_evidence(cls: ast.ClassDef, module: ast.Module) -> _SoupEvidence | None:
    if is_skipped_stateful_class(cls) or any(base_name(base) in _VISITOR_BASES for base in cls.bases):
        return None
    methods = [item for item in cls.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]
    latches = _event_latches(methods, _init_false_attrs(cls, methods))
    if latches is None:
        return None
    readers = _method_readers(methods, latches) + _instance_readers(module, cls.name, latches)
    if not readers:
        return None
    return _SoupEvidence(tuple(sorted(latches)), readers)


def _event_latches(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], unset: frozenset[str]
) -> frozenset[str] | None:
    later = [method for method in methods if method.name != "__init__"]
    if any(_self_aug_attr(statement) in unset for method in later for statement in scope_statements(method.body)):
        return None
    writes = [write for method in later for write in _flag_writes(method.body, _Trigger(method.lineno), unset)]
    reset = {write.attr for write in writes if not _is_true(write.value)}
    triggers: dict[str, set[_Trigger]] = {}
    for write in writes:
        if write.attr not in reset:
            triggers.setdefault(write.attr, set()).add(write.trigger)
    if len({frozenset(found) for found in triggers.values()}) < _MIN_LATCHES:
        return None
    return frozenset(triggers)


def _is_true(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and value.value is True


def _method_readers(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], latches: frozenset[str]
) -> tuple[str, ...]:
    return tuple(
        method.name for method in methods if method.name != "__init__" and _method_guards_multiple(method.body, latches)
    )


def _init_false_attrs(cls: ast.ClassDef, methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]) -> frozenset[str]:
    writes = [*dataclass_field_defaults(cls)]
    for method in methods:
        if method.name == "__init__":
            writes.extend(write for statement in scope_statements(method.body) for write in self_writes(statement))
    return frozenset(
        write.attr for write in writes if isinstance(write.value, ast.Constant) and write.value.value is False
    )


def _flag_writes(body: Sequence[ast.stmt], trigger: _Trigger, attrs: frozenset[str]) -> Iterator[_LatchWrite]:
    for statement in body:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield from (
            _LatchWrite(write.attr, write.value, trigger) for write in self_writes(statement) if write.attr in attrs
        )
        for branch in _branches(statement, trigger):
            yield from _flag_writes(branch.body, branch.trigger, attrs)


def _branches(statement: ast.stmt, trigger: _Trigger) -> list[_Branch]:
    match statement:
        case ast.If(body=then, orelse=orelse):
            return [
                _Branch(then, _Trigger(statement.lineno)),
                _Branch(orelse, _Trigger(statement.lineno, otherwise=True)),
            ]
        case ast.Match(cases=cases):
            return [_Branch(case.body, _Trigger(case.pattern.lineno)) for case in cases]
        case (
            ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return [_Branch(body, trigger), _Branch(orelse, trigger)]
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return [_Branch(body, trigger)]
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return [_Branch(block, trigger) for block in (body, *(handler.body for handler in handlers), orelse, final)]
        case _:
            return []


def _instance_readers(module: ast.Module, class_name: str, latches: frozenset[str]) -> tuple[str, ...]:
    return tuple(
        function.name
        for function in walk_ast(module)
        if isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        and len(_instance_guards(function.body, _instances(function.body, class_name), latches)) >= _MIN_LATCHES
    )


def _instances(body: Sequence[ast.stmt], class_name: str) -> set[str]:
    names: set[str] = set()
    for statement in scope_statements(body):
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=ast.Call(func=ast.Name(id=called)))
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.Call(func=ast.Name(id=called)))
            ) if called == class_name:
                names.add(name)
            case _:
                pass
    return names


def _instance_guards(body: list[ast.stmt], instances: AbstractSet[str], latches: frozenset[str]) -> set[str]:
    tests: list[ast.expr] = [statement.test for statement in scope_statements(body) if isinstance(statement, ast.If)]
    tests.extend(
        expr.test if isinstance(expr, ast.IfExp) else expr
        for expr in scope_expressions(body)
        if isinstance(expr, (ast.IfExp, ast.BoolOp))
    )
    return {
        node.attr
        for test in tests
        for node in walk_ast(test)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in instances
        and node.attr in latches
    }


def _init_bool_attrs(cls: ast.ClassDef, methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef]) -> frozenset[str]:
    attrs: set[str] = set()
    for write in dataclass_field_defaults(cls):
        match write.value:
            case ast.Constant(value=bool()):
                attrs.add(write.attr)
            case _:
                pass
    for method in methods:
        if method.name != "__init__":
            continue
        for statement in scope_statements(method.body):
            for write in self_writes(statement):
                match write.value:
                    case ast.Constant(value=bool()):
                        attrs.add(write.attr)
                    case _:
                        pass
    return frozenset(attrs)


def _mutated_bool_attrs(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], init_bools: frozenset[str]
) -> frozenset[str]:
    mutated: set[str] = set()
    for method in methods:
        for statement in scope_statements(method.body):
            mutated.update(write.attr for write in self_writes(statement) if write.attr in init_bools)
            if (aug_attr := _self_aug_attr(statement)) is not None and aug_attr in init_bools:
                mutated.add(aug_attr)
    return frozenset(mutated)


def _self_aug_attr(statement: ast.stmt) -> str | None:
    match statement:
        case ast.AugAssign(target=ast.Attribute(value=ast.Name(id="self"), attr=attr)):
            return attr
        case _:
            return None


def _method_guards_multiple(body: Sequence[ast.stmt], mutated: frozenset[str]) -> bool:
    guarded: set[str] = set()
    for statement in scope_statements(body):
        match statement:
            case ast.If(test=test):
                guarded.update(_self_attrs_in(test, mutated))
            case _:
                pass
    for expr in scope_expressions(body):
        match expr:
            case ast.IfExp(test=test):
                guarded.update(_self_attrs_in(test, mutated))
            case ast.BoolOp():
                guarded.update(_self_attrs_in(expr, mutated))
            case _:
                pass
    return len(guarded) >= _MIN_METHOD_BOOLS


def _self_attrs_in(expr: ast.expr, candidates: frozenset[str]) -> set[str]:
    found: set[str] = set()
    stack: list[ast.AST] = [expr]
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.Attribute(value=ast.Name(id="self"), attr=attr) if attr in candidates:
                found.add(attr)
            case _:
                pass
        stack.extend(child_nodes(node))
    return found


def _format_readers(readers: tuple[str, ...]) -> str:
    return ", ".join(f"`{name}`" for name in readers[:_MAX_DISPLAYED_FLAGS])


def _format_flags(flags: tuple[str, ...]) -> str:
    shown = [f"`self.{name}`" for name in flags[:_MAX_DISPLAYED_FLAGS]]
    remaining = len(flags) - len(shown)
    if remaining > 0:
        shown.append(f"+{remaining} more")
    return ", ".join(shown)
