from __future__ import annotations

import ast
from dataclasses import dataclass
from enum import StrEnum
from io import StringIO
import tokenize
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins, type_parameter_shadow
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext

_BAD = "from collections import defaultdict\ndef group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return dict(groups)\n"
_GOOD = "from collections import defaultdict\ndef group(rows):\n    groups = defaultdict(list)\n    for key, value in rows:\n        groups[key].append(value)\n    return dict(groups)\n"
_BAD_COUNTER = "def tally(items):\n    counts = {}\n    for item in items:\n        counts[item] = counts.get(item, 0) + 1\n    return dict(counts)\n"
_GOOD_COUNTER = "from collections import Counter\ndef tally(items):\n    return dict(Counter(items))\n"
_BAD_SET = "def index_tags(rows):\n    tags = {}\n    for key, tag in rows:\n        tags.setdefault(key, set()).add(tag)\n    return dict(tags)\n"
_GOOD_SET = "from collections import defaultdict\ndef index_tags(rows):\n    tags = defaultdict(set)\n    for key, tag in rows:\n        tags[key].add(tag)\n    return dict(tags)\n"


class _FactoryKind(StrEnum):
    LIST = "list"
    DICT = "dict"
    SET = "set"


class _CounterKind(StrEnum):
    COUNTER = "counter"
    INT = "int"
    FLOAT = "float"


_LOCALS_OR_VARS: Final = frozenset({"locals", "vars"})
_DICT_VALUES: Final = frozenset(
    {
        "AbstractSet",
        "Collection",
        "Iterable",
        "JsonValue",
        "Mapping",
        "MutableMapping",
        "MutableSequence",
        "MutableSet",
        "Sequence",
        "dict",
        "list",
        "object",
        "set",
    }
)
_SETDEFAULT_ARG_COUNT: Final = 2
_UNSAFE_KEY_NODES = (ast.Starred, ast.Yield, ast.YieldFrom)
_UNSAFE_STEP_NODES = (ast.NamedExpr, ast.Yield, ast.YieldFrom)


@dataclass(frozen=True, slots=True)
class _SourceLayout:
    stripped: str
    lines: tuple[str, ...]
    line_starts: tuple[int, ...]
    comment_offsets: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class _SpanOffsets:
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class _AutofixReady:
    context: PythonFileContext
    facts: AnnotationOrigins
    source_hash: str
    layout: _SourceLayout


@dataclass(frozen=True, slots=True)
class _DeclarationFix:
    expression: str
    edit: TextEdit


@final
class _AutofixSession:
    __slots__ = ("_checked", "_context", "_facts", "_ready")

    def __init__(self, context: PythonFileContext, facts: AnnotationOrigins) -> None:
        self._context = context
        self._facts = facts
        self._checked = False
        self._ready: _AutofixReady | None = None

    def ready(self) -> _AutofixReady | None:
        if not self._checked:
            self._checked = True
            if (
                _file_allows_autofix(self._context, self._facts)
                and (layout := _build_source_layout(self._context.source)) is not None
            ):
                self._ready = _AutofixReady(
                    context=self._context,
                    facts=self._facts,
                    source_hash=python_source_hash(self._context.source),
                    layout=layout,
                )
        return self._ready


@dataclass(frozen=True, slots=True)
class _SetdefaultCall:
    call: ast.Call
    key: ast.expr
    anchor: ast.AST
    factory_kind: _FactoryKind


@dataclass(frozen=True, slots=True)
class _CounterUpdate:
    assign: ast.Assign
    target: ast.Subscript
    step: ast.expr
    factory_name: str


@final
class PreferDefaultdict(Rule):
    id = "prefer-defaultdict"
    code = "SARJ579"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use defaultdict or Counter for locally owned grouping and frequency-counting dictionaries.",
        rationale=(
            "setdefault(key, []), setdefault(key, set()), and setdefault(key, {}) construct a new empty container "
            "on every grouping iteration, including keys already present, and manual counts[k] = counts.get(k, 0) + 1 "
            "loops obscure a declarative fold. A declared factory or Counter keeps accumulation concise and avoids "
            "discarded defaults."
        ),
        remediation=(
            "Use collections.defaultdict(list), defaultdict(set), or defaultdict(dict) for local grouping "
            "accumulators, and collections.Counter (or defaultdict(int)/defaultdict(float)) for local counting "
            "accumulators. Preserve ordering, missing-key behavior and the concrete type at any returned boundary."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Checks fresh function-local empty dict literals whose stable binding is used for loop-local grouping or counting and read-only items/keys/values or native len/dict calls.",
            "Chained setdefault(key, []).append(value) is an error. Split list-bucket updates, setdefault(key, set()) / setdefault(key, {}) grouping, and counts[k] = counts.get(k, 0) + step frequency accumulation are warnings. Extra bucket reads, including in nested scopes, and rebinding abstain.",
            "Returned dictionaries, indexing, get/membership probes, aliases, captures, rebinding and opaque escapes abstain because defaultdict/Counter can change missing-key and concrete-type behavior. Nonempty defaults, custom mappings, grouping outside loops and loop else suites remain allowed.",
            "One finding is emitted per local accumulator. Cardinality and repeated-key frequency are not inferred; this is an organization grouping policy rather than a guaranteed speedup. Tests remain in scope; generated or malformed sources are excluded.",
            "Safe autofix rewrites grouping accumulators to defaultdict(list|set|dict) and counting accumulators to defaultdict(int|float) with += only when collections.defaultdict is already bound at module runtime scope (outside TYPE_CHECKING) and unshadowed, the target factory builtin is unshadowed without builtin-namespace mutations or frame/locals/vars inspection, all updates on the accumulator share one factory or numeric kind, counter keys are bare names with dict.get(key, 0) on the left of +, a counter step inside a try or with statement is a number and no step reads the accumulator, and no comments appear inside any rewritten span. In a function with annotations the accumulator must declare its type, its values must be int or float for a counter and a standard list, set or mapping for a group (not a TypedDict or an alias), because type checkers can't infer the key type of a bare defaultdict.",
        ),
        examples={
            "list-grouping": RuleExample(
                title="A loop repeats the list default",
                outcome=ExampleOutcome.MATCH,
                files={"app/group.py": _BAD},
                focus_path="app/group.py",
                expected_count=1,
                public=True,
                fixed_files={"app/group.py": _GOOD},
            ),
            "declared-list-factory": RuleExample(
                title="The accumulator declares one list factory",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/group.py": _GOOD},
                focus_path="app/group.py",
                expected_count=0,
                public=True,
            ),
            "manual-frequency-counter": RuleExample(
                scenario="frequency-counter",
                title="A loop manually increments counts with dict.get(key, 0)",
                outcome=ExampleOutcome.MATCH,
                files={"app/tally.py": _BAD_COUNTER},
                focus_path="app/tally.py",
                expected_count=1,
                public=True,
            ),
            "declarative-counter": RuleExample(
                scenario="frequency-counter",
                title="collections.Counter tallies frequencies directly",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tally.py": _GOOD_COUNTER},
                focus_path="app/tally.py",
                expected_count=0,
                public=True,
            ),
            "set-grouping": RuleExample(
                scenario="set-grouping",
                title="A loop repeats setdefault(key, set())",
                outcome=ExampleOutcome.MATCH,
                files={"app/tags.py": _BAD_SET},
                focus_path="app/tags.py",
                expected_count=1,
                public=True,
            ),
            "declared-set-factory": RuleExample(
                scenario="set-grouping",
                title="defaultdict(set) declares the bucket factory once",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tags.py": _GOOD_SET},
                focus_path="app/tags.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or ("setdefault" not in context.symbol_source and "get" not in context.symbol_source)
        ):
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        reported: set[ast.AST] = set()
        autofix_session = _AutofixSession(context, facts)
        if "setdefault" in context.symbol_source:
            self._collect_setdefault_findings(context, facts, findings, reported, autofix_session)
        if "get" in context.symbol_source:
            self._collect_counter_findings(context, facts, findings, reported, autofix_session)
        return sorted(findings, key=lambda item: (item.line, item.col))

    def _collect_setdefault_findings(
        self,
        context: PythonFileContext,
        facts: AnnotationOrigins,
        findings: list[Diagnostic],
        reported: set[ast.AST],
        autofix_session: _AutofixSession,
    ) -> None:
        for call in context.nodes(ast.Call):
            match call.func:
                case ast.Attribute(attr="setdefault", value=ast.Name() as receiver):
                    pass
                case _:
                    continue
            if (match_result := _grouping_match(call, facts)) is None:
                continue
            anchor, factory_kind, is_blocking = match_result
            binding = facts.provenance.binding(receiver.id, receiver)
            if binding is None or binding in reported or not _local_accumulator(receiver, binding, facts):
                continue
            reported.add(binding)
            if not context.suppressions.is_suppressed(anchor.lineno, self.code):
                fixes = (
                    _build_grouping_fix(
                        binding,
                        facts.provenance.binding_reads(receiver.id, binding),
                        autofix_session.ready(),
                        self.code,
                    )
                    if isinstance(binding, ast.Name)
                    else ()
                )
                findings.append(
                    Diagnostic(
                        context.path,
                        anchor.lineno,
                        anchor.col_offset + 1,
                        self.code,
                        _grouping_message(factory_kind),
                        severity=Severity.ERROR if is_blocking else Severity.WARNING,
                        fixes=fixes,
                    )
                )

    def _collect_counter_findings(
        self,
        context: PythonFileContext,
        facts: AnnotationOrigins,
        findings: list[Diagnostic],
        reported: set[ast.AST],
        autofix_session: _AutofixSession,
    ) -> None:
        for assignment in context.nodes(ast.Assign):
            if (counter_match := _counter_update(assignment, context)) is None:
                continue
            receiver, counter_kind = counter_match
            binding = facts.provenance.binding(receiver.id, receiver)
            if binding is None or binding in reported or not _local_counter_accumulator(receiver, binding, facts):
                continue
            reported.add(binding)
            if not context.suppressions.is_suppressed(assignment.lineno, self.code):
                fixes = (
                    _build_counter_fix(
                        binding,
                        facts.provenance.binding_reads(receiver.id, binding),
                        autofix_session.ready(),
                        self.code,
                    )
                    if isinstance(binding, ast.Name)
                    else ()
                )
                findings.append(
                    Diagnostic(
                        context.path,
                        assignment.lineno,
                        assignment.col_offset + 1,
                        self.code,
                        _counter_message(counter_kind),
                        severity=Severity.WARNING,
                        fixes=fixes,
                    )
                )


def _grouping_message(factory_kind: _FactoryKind) -> str:
    match factory_kind:
        case _FactoryKind.LIST:
            return "Declare defaultdict(list) for this local grouping accumulator instead of allocating [] in every setdefault call; preserve missing-key and return-type contracts."
        case _FactoryKind.SET:
            return "Declare defaultdict(set) for this local grouping accumulator instead of allocating set() in every setdefault call; preserve missing-key and return-type contracts."
        case _FactoryKind.DICT:
            return "Declare defaultdict(dict) for this local grouping accumulator instead of allocating {} in every setdefault call; preserve missing-key and return-type contracts."


def _counter_message(counter_kind: _CounterKind) -> str:
    match counter_kind:
        case _CounterKind.COUNTER:
            return "Use collections.Counter or defaultdict(int) for this local frequency accumulator instead of repeating dict.get(key, 0) + 1."
        case _CounterKind.INT:
            return "Use collections.defaultdict(int) for this local numeric accumulator instead of repeating dict.get(key, 0) + step."
        case _CounterKind.FLOAT:
            return "Use collections.defaultdict(float) for this local numeric accumulator instead of repeating dict.get(key, 0.0) + step."


def _grouping_match(
    call: ast.Call, facts: AnnotationOrigins
) -> tuple[ast.Call | ast.Assign | ast.AnnAssign, _FactoryKind, bool] | None:
    context = facts.context
    match call.args:
        case [key, default] if not call.keywords and _inside_loop_body(call, context):
            factory_kind = _setdefault_factory_kind(default, facts)
        case _:
            return None
    if factory_kind is None:
        return None
    if factory_kind is _FactoryKind.LIST:
        if _chained_method(call, context, frozenset({"append"})):
            return call, _FactoryKind.LIST, True
    elif factory_kind is _FactoryKind.SET:
        if _chained_method(call, context, frozenset({"add", "update"})):
            return call, _FactoryKind.SET, False
    elif _chained_dict_mutation(call, context):
        return call, _FactoryKind.DICT, False
    if isinstance(key, ast.Starred):
        return None
    split = _split_bucket_assignment(call, facts, factory_kind)
    return None if split is None else (split, factory_kind, False)


def _setdefault_factory_kind(default: ast.expr, facts: AnnotationOrigins) -> _FactoryKind | None:
    match default:
        case ast.List(elts=[]):
            return _FactoryKind.LIST
        case ast.Dict(keys=[]):
            return _FactoryKind.DICT
        case ast.Call(func=func, args=[], keywords=[]) if facts.builtin(func, "set", default):
            return _FactoryKind.SET
        case _:
            return None


def _chained_method(call: ast.Call, context: PythonFileContext, methods: frozenset[str]) -> bool:
    match context.parents.get(call):
        case ast.Attribute(attr=method_name) as method if method_name in methods:
            pass
        case _:
            return False
    match context.parents.get(method):
        case ast.Call(func=func, args=[_], keywords=[]):
            return func is method
        case _:
            return False


def _chained_dict_mutation(call: ast.Call, context: PythonFileContext) -> bool:
    if _chained_method(call, context, frozenset({"update"})):
        return True
    match context.parents.get(call):
        case ast.Subscript(value=value, ctx=ast.Store()) if value is call:
            return True
        case _:
            return False


def _split_bucket_assignment(
    call: ast.Call, facts: AnnotationOrigins, factory_kind: _FactoryKind
) -> ast.Assign | ast.AnnAssign | None:
    context = facts.context
    match context.parents.get(call):
        case (
            ast.Assign(targets=[ast.Name() as target], value=value)
            | ast.AnnAssign(target=ast.Name() as target, value=value)
        ) as assignment if value is call:
            pass
        case _:
            return None
    provenance = facts.provenance
    scope = provenance.scope(target)
    if target.id in provenance.external_bindings or provenance.binding(target.id, target) is not target:
        return None
    reads = [read for read in provenance.reads.get(target.id, ()) if provenance.contains(scope, read)]
    match reads:
        case [read]:
            pass
        case _:
            return None
    statement = _bucket_update_statement(read, context, factory_kind)
    if statement is None or (suite := context.parents.get(statement)) is None:
        return None
    return assignment if previous_statements(statement, suite)[-1:] == (assignment,) else None


def _bucket_update_statement(read: ast.Name, context: PythonFileContext, factory_kind: _FactoryKind) -> ast.stmt | None:
    parent = context.parents.get(read)
    if (
        factory_kind is _FactoryKind.DICT
        and isinstance(parent, ast.Subscript)
        and parent.value is read
        and isinstance(parent.ctx, ast.Store)
    ):
        assign = context.parents.get(parent)
        if isinstance(assign, ast.Assign) and assign.targets == [parent]:
            return assign
        return None
    allowed = {
        _FactoryKind.LIST: frozenset({"append", "extend"}),
        _FactoryKind.SET: frozenset({"add", "update"}),
        _FactoryKind.DICT: frozenset({"update"}),
    }[factory_kind]
    if not isinstance(parent, ast.Attribute) or parent.attr not in allowed:
        return None
    update = context.parents.get(parent)
    match update:
        case ast.Call(func=func, args=[argument], keywords=[]) if func is parent and not isinstance(
            argument, ast.Starred
        ):
            pass
        case _:
            return None
    statement = context.parents.get(update)
    return statement if isinstance(statement, ast.Expr) else None


def _counter_update(assignment: ast.Assign, context: PythonFileContext) -> tuple[ast.Name, _CounterKind] | None:
    if len(assignment.targets) != 1 or not _inside_loop_body(assignment, context):
        return None
    target = assignment.targets[0]
    if not isinstance(target, ast.Subscript) or not isinstance(target.value, ast.Name):
        return None
    if not isinstance(assignment.value, ast.BinOp) or not isinstance(assignment.value.op, ast.Add):
        return None
    receiver = target.value
    get_and_step = _extract_get_and_step(assignment.value.left, assignment.value.right, receiver.id, target.slice)
    if get_and_step is None:
        return None
    default_zero, step = get_and_step
    if type(default_zero) is int and isinstance(step, ast.Constant) and type(step.value) is int and step.value == 1:
        return receiver, _CounterKind.COUNTER
    return receiver, _CounterKind.FLOAT if type(default_zero) is float else _CounterKind.INT


def _extract_get_and_step(
    left: ast.expr, right: ast.expr, receiver_name: str, key: ast.expr
) -> tuple[int | float, ast.expr] | None:
    for candidate, step in ((left, right), (right, left)):
        if (zero := _matching_zero_get(candidate, receiver_name, key)) is not None:
            return zero, step
    return None


def _matching_zero_get(expr: ast.expr, receiver_name: str, key: ast.expr) -> int | float | None:
    match expr:
        case ast.Call(
            func=ast.Attribute(value=ast.Name(id=name), attr="get"),
            args=[get_key, ast.Constant(value=zero)],
            keywords=[],
        ) if (
            name == receiver_name
            and isinstance(zero, int | float)
            and not isinstance(zero, bool)
            and zero == 0
            and ast.dump(get_key) == ast.dump(key)
        ):
            return zero
        case _:
            return None


def _inside_loop_body(node: ast.AST, context: PythonFileContext) -> bool:
    current: ast.AST = node
    while (parent := context.parents.get(current)) is not None:
        match parent:
            case ast.For() | ast.AsyncFor() | ast.While():
                return current in parent.body
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Lambda():
                return False
            case _:
                pass
        current = parent
    return False


def _local_accumulator(receiver: ast.Name, binding: ast.AST, facts: AnnotationOrigins) -> bool:
    scope = _fresh_empty_local_dict_scope(binding, facts)
    if scope is None:
        return False
    reads = facts.provenance.binding_reads(receiver.id, binding)
    return bool(reads) and all(facts.provenance.scope(read) is scope and _grouping_read(read, facts) for read in reads)


def _local_counter_accumulator(receiver: ast.Name, binding: ast.AST, facts: AnnotationOrigins) -> bool:
    scope = _fresh_empty_local_dict_scope(binding, facts)
    if scope is None:
        return False
    reads = facts.provenance.binding_reads(receiver.id, binding)
    return bool(reads) and all(facts.provenance.scope(read) is scope and _counter_read(read, facts) for read in reads)


def _fresh_empty_local_dict_scope(
    binding: ast.AST, facts: AnnotationOrigins
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    context = facts.context
    scope = facts.provenance.scope(binding)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or not isinstance(binding, ast.Name):
        return None
    declaration = context.parents.get(binding)
    if not (
        isinstance(declaration, ast.Assign | ast.AnnAssign)
        and isinstance(declaration.value, ast.Dict)
        and not declaration.value.keys
    ):
        return None
    if isinstance(declaration, ast.Assign) and len(declaration.targets) != 1:
        return None
    return scope


def _grouping_read(read: ast.Name, facts: AnnotationOrigins) -> bool:
    context = facts.context
    parent = context.parents.get(read)
    if isinstance(parent, ast.Attribute):
        call = context.parents.get(parent)
        if not isinstance(call, ast.Call) or call.func is not parent:
            return False
        if parent.attr == "setdefault":
            return _grouping_match(call, facts) is not None
        return parent.attr in {"items", "keys", "values"} and not call.args and not call.keywords
    return _readonly_dict_call_read(read, parent, facts)


def _counter_read(read: ast.Name, facts: AnnotationOrigins) -> bool:
    context = facts.context
    parent = context.parents.get(read)
    if isinstance(parent, ast.Subscript) and parent.value is read and isinstance(parent.ctx, ast.Store):
        assign = context.parents.get(parent)
        return isinstance(assign, ast.Assign) and _counter_update(assign, context) is not None
    if isinstance(parent, ast.Attribute):
        call = context.parents.get(parent)
        if not isinstance(call, ast.Call) or call.func is not parent:
            return False
        if parent.attr == "get":
            binop = context.parents.get(call)
            assign = context.parents.get(binop) if isinstance(binop, ast.BinOp) else None
            return isinstance(assign, ast.Assign) and _counter_update(assign, context) is not None
        return parent.attr in {"items", "keys", "values"} and not call.args and not call.keywords
    return _readonly_dict_call_read(read, parent, facts)


def _readonly_dict_call_read(read: ast.Name, parent: ast.AST | None, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(parent, ast.Call)
        and len(parent.args) == 1
        and parent.args[0] is read
        and not parent.keywords
        and any(facts.builtin(parent.func, name, parent) for name in ("dict", "len"))
    )


def _file_allows_autofix(context: PythonFileContext, facts: AnnotationOrigins) -> bool:
    from sarj_python_lint._autofix_docs import frame_metadata_observed  # ruff: ignore[import-outside-top-level] -- avoid rules/__init__ circular import.

    provenance = facts.provenance
    return (
        provenance.builtin_namespace_untouched
        and not context.has_wildcard_import
        and not provenance.wildcard
        and not context.dynamic_namespace
        and not provenance.mock_namespace_patching
        and not frame_metadata_observed(context)
        and not _uses_locals_or_vars(context)
    )


def _uses_locals_or_vars(context: PythonFileContext) -> bool:
    return any(node.id in _LOCALS_OR_VARS for node in context.nodes(ast.Name))


def _build_grouping_fix(
    binding: ast.Name, reads: Sequence[ast.Name], state: _AutofixReady | None, code: str
) -> tuple[Fix, ...]:
    if (
        state is None
        or not (calls := _collect_safe_setdefault_calls(reads, state.facts, code))
        or len(factory_kinds := {item.factory_kind for item in calls}) != 1
    ):
        return ()
    factory_name = next(iter(factory_kinds)).value
    if (decl_fix := _build_declaration_fix(binding, factory_name, state, code)) is None:
        return ()
    edits: list[TextEdit] = [decl_fix.edit]
    for item in calls:
        if (key_text := _node_segment(item.key, state.layout)) is None or (
            edit := _replace_node_checked(item.call, f"{binding.id}[{key_text}]", state.layout)
        ) is None:
            return ()
        edits.append(edit)
    return (Fix(f"Use {decl_fix.expression}({factory_name})", AutofixPolicy.SAFE, state.source_hash, tuple(edits)),)


def _build_counter_fix(
    binding: ast.Name, reads: Sequence[ast.Name], state: _AutofixReady | None, code: str
) -> tuple[Fix, ...]:
    if (
        state is None
        or not isinstance(scope := state.facts.provenance.scope(binding), ast.FunctionDef | ast.AsyncFunctionDef)
        or not (updates := _collect_safe_counter_updates(binding, reads, scope, state.context, code))
        or len(factory_names := {item.factory_name for item in updates}) != 1
    ):
        return ()
    factory_name = next(iter(factory_names))
    if (decl_fix := _build_declaration_fix(binding, factory_name, state, code)) is None:
        return ()
    edits: list[TextEdit] = [decl_fix.edit]
    for item in updates:
        target_text = _node_segment(item.target, state.layout)
        step_text = _node_segment(item.step, state.layout)
        if target_text is None or step_text is None:
            return ()
        rhs = _format_augassign_rhs(item.step, step_text)
        if (edit := _replace_node_checked(item.assign, f"{target_text} += {rhs}", state.layout)) is None:
            return ()
        edits.append(edit)
    return (Fix(f"Use {decl_fix.expression}({factory_name})", AutofixPolicy.SAFE, state.source_hash, tuple(edits)),)


def _build_declaration_fix(
    binding: ast.Name, factory_name: str, state: _AutofixReady, code: str
) -> _DeclarationFix | None:
    if (
        (declaration := _safe_empty_dict_declaration(binding, state, code)) is None
        or declaration.value is None
        or not _keeps_declared_type(declaration, factory_name, state)
        or (defaultdict_expr := _bound_defaultdict_expression(declaration, state.context)) is None
        or (edit := _replace_node_checked(declaration.value, f"{defaultdict_expr}({factory_name})", state.layout))
        is None
    ):
        return None
    return _DeclarationFix(expression=defaultdict_expr, edit=edit)


def _keeps_declared_type(declaration: ast.Assign | ast.AnnAssign, factory_name: str, state: _AutofixReady) -> bool:
    if not _factory_builtin_unshadowed(factory_name, declaration, state.facts):
        return False
    match declaration:
        case ast.Assign():
            return not _is_annotated(state.facts.provenance.scope(declaration))
        case ast.AnnAssign(annotation=ast.Subscript(slice=ast.Tuple(elts=[_, value]))):
            if factory_name not in _CounterKind:
                return terminal_name(value.value if isinstance(value, ast.Subscript) else value) in _DICT_VALUES
            return isinstance(value, ast.Name) and value.id in {factory_name, "float"}
        case _:
            return False


def _is_annotated(scope: ast.AST | None) -> bool:
    return isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) and (
        scope.returns is not None
        or any(isinstance(node, ast.arg) and node.annotation is not None for node in walk_ast(scope.args))
    )


def _safe_empty_dict_declaration(
    binding: ast.Name, state: _AutofixReady, code: str
) -> ast.Assign | ast.AnnAssign | None:
    if binding.id in state.facts.provenance.external_bindings:
        return None
    match state.context.parents.get(binding):
        case (
            ast.Assign(targets=[_], value=ast.Dict(keys=[])) | ast.AnnAssign(value=ast.Dict(keys=[]))
        ) as declaration if not state.context.suppressions.is_suppressed(declaration.lineno, code):
            return declaration
        case _:
            return None


def _collect_safe_setdefault_calls(
    reads: Sequence[ast.Name], facts: AnnotationOrigins, code: str
) -> tuple[_SetdefaultCall, ...]:
    context = facts.context
    calls: list[_SetdefaultCall] = []
    for read in reads:
        parent = context.parents.get(read)
        if not (isinstance(parent, ast.Attribute) and parent.attr == "setdefault"):
            continue
        call = context.parents.get(parent)
        if (
            not isinstance(call, ast.Call)
            or call.func is not parent
            or len(call.args) != _SETDEFAULT_ARG_COUNT
            or call.keywords
            or (matched := _grouping_match(call, facts)) is None
        ):
            return ()
        anchor, factory_kind, _is_blocking = matched
        key = call.args[0]
        if (
            isinstance(key, _UNSAFE_KEY_NODES)
            or context.suppressions.is_suppressed(call.lineno, code)
            or context.suppressions.is_suppressed(anchor.lineno, code)
        ):
            return ()
        calls.append(_SetdefaultCall(call=call, key=key, anchor=anchor, factory_kind=factory_kind))
    return tuple(calls)


def _collect_safe_counter_updates(
    binding: ast.Name,
    reads: Sequence[ast.Name],
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    code: str,
) -> tuple[_CounterUpdate, ...]:
    assignments: dict[int, ast.Assign] = {}
    get_assignments: set[int] = set()
    for read in reads:
        if not _record_counter_read(read, context, assignments, get_assignments):
            return ()
    if not assignments or not get_assignments.issubset(assignments):
        return ()
    updates: list[_CounterUpdate] = []
    for assign in assignments.values():
        if (update := _safe_counter_update(assign, binding.id, scope, context, code)) is None:
            return ()
        updates.append(update)
    return tuple(updates)


def _record_counter_read(
    read: ast.Name,
    context: PythonFileContext,
    assignments: dict[int, ast.Assign],
    get_assignments: set[int],
) -> bool:
    match context.parents.get(read):
        case ast.Subscript(value=value, ctx=ast.Store()) as subscript if value is read:
            assign = context.parents.get(subscript)
            if not isinstance(assign, ast.Assign):
                return False
            assignments[id(assign)] = assign
        case ast.Attribute(attr="get") as attr:
            if (assign := _enclosing_get_assignment(attr, context.parents)) is None:
                return False
            get_assignments.add(id(assign))
        case _:
            pass
    return True


def _enclosing_get_assignment(attr: ast.Attribute, parents: Mapping[ast.AST, ast.AST]) -> ast.Assign | None:
    call = parents.get(attr)
    binop = parents.get(call) if isinstance(call, ast.Call) else None
    assign = parents.get(binop) if isinstance(binop, ast.BinOp) else None
    return assign if isinstance(assign, ast.Assign) else None


def _safe_counter_update(
    assign: ast.Assign,
    receiver_name: str,
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    code: str,
) -> _CounterUpdate | None:
    match assign:
        case ast.Assign(
            targets=[ast.Subscript(value=ast.Name(id=name), slice=ast.Name() as key) as target],
            value=ast.BinOp(left=left, op=ast.Add(), right=step),
        ) if name == receiver_name and not context.suppressions.is_suppressed(assign.lineno, code):
            pass
        case _:
            return None
    if (
        (zero := _matching_zero_get(left, receiver_name, key)) is None
        or any(isinstance(node, _UNSAFE_STEP_NODES) for node in walk_ast(step))
        or any(isinstance(node, ast.Name) and node.id == receiver_name for node in walk_ast(step))
        or (not _is_number(step) and _failure_may_be_caught(assign, scope, context.parents))
    ):
        return None
    factory_name = "float" if type(zero) is float else "int"
    return _CounterUpdate(assign=assign, target=target, step=step, factory_name=factory_name)


def _is_number(step: ast.expr) -> bool:
    return isinstance(step, ast.Constant) and type(step.value) in {int, float}


def _failure_may_be_caught(
    node: ast.AST,
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
    parents: Mapping[ast.AST, ast.AST],
) -> bool:
    parent = parents.get(node)
    while parent is not None and parent is not scope:
        if isinstance(parent, ast.Try | ast.TryStar | ast.With | ast.AsyncWith):
            return True
        parent = parents.get(parent)
    return False


def _factory_builtin_unshadowed(factory_name: str, at: ast.AST, facts: AnnotationOrigins) -> bool:
    return facts.builtin(ast.Name(id=factory_name, ctx=ast.Load()), factory_name, at)


def _bound_defaultdict_expression(usage_node: ast.AST, context: PythonFileContext) -> str | None:
    tree = context.tree
    if tree is None:
        return None
    usage_line = usage_node.lineno if isinstance(usage_node, ast.stmt | ast.expr) else 0
    return _direct_defaultdict_binding(tree, usage_node, usage_line, context) or _collections_module_binding(
        tree, usage_node, usage_line, context
    )


def _direct_defaultdict_binding(
    tree: ast.Module, usage_node: ast.AST, usage_line: int, context: PythonFileContext
) -> str | None:
    for statement in tree.body:
        if (
            not isinstance(statement, ast.ImportFrom)
            or statement.module != "collections"
            or statement.level != 0
            or (statement.end_lineno or statement.lineno) >= usage_line
        ):
            continue
        for alias in statement.names:
            local_name = alias.asname or alias.name
            if alias.name == "defaultdict" and _collections_binding_is_stable(
                local_name,
                tree=tree,
                usage_node=usage_node,
                context=context,
                is_module=False,
                expected_asname=alias.asname,
            ):
                return local_name
    return None


def _collections_module_binding(
    tree: ast.Module, usage_node: ast.AST, usage_line: int, context: PythonFileContext
) -> str | None:
    for statement in tree.body:
        if not isinstance(statement, ast.Import) or (statement.end_lineno or statement.lineno) >= usage_line:
            continue
        for alias in statement.names:
            root = alias.asname or "collections"
            if alias.name == "collections" and _collections_binding_is_stable(
                root,
                tree=tree,
                usage_node=usage_node,
                context=context,
                is_module=True,
                expected_asname=alias.asname,
            ):
                return f"{root}.defaultdict"
    return None


def _collections_binding_is_stable(
    root: str,
    *,
    tree: ast.Module,
    usage_node: ast.AST,
    context: PythonFileContext,
    is_module: bool,
    expected_asname: str | None,
) -> bool:
    if root in context.static_resource_provenance.mutated or root in context.binding_inventory.external_bindings:
        return False
    module_bindings = context.binding_inventory.bindings.get(tree, {}).get(root, ())
    return (
        bool(module_bindings)
        and all(
            _matches_collections_binding(
                binding, root=root, is_module=is_module, expected_asname=expected_asname, context=context
            )
            for binding in module_bindings
        )
        and _unshadowed_in_enclosing_scopes(root, tree, usage_node, context)
    )


def _matches_collections_binding(
    binding: ast.AST,
    *,
    root: str,
    is_module: bool,
    expected_asname: str | None,
    context: PythonFileContext,
) -> bool:
    if not isinstance(binding, ast.alias):
        return False
    parent = context.parents.get(binding)
    if is_module:
        return isinstance(parent, ast.Import) and (
            binding.name.partition(".")[0] == root
            if expected_asname is None and binding.asname is None
            else binding.name == "collections" and binding.asname == expected_asname
        )
    return (
        isinstance(parent, ast.ImportFrom)
        and parent.module == "collections"
        and parent.level == 0
        and binding.name == "defaultdict"
        and binding.asname == expected_asname
    )


def _unshadowed_in_enclosing_scopes(
    root: str, tree: ast.Module, usage_node: ast.AST, context: PythonFileContext
) -> bool:
    if type_parameter_shadow(root, usage_node, context):
        return False
    bindings = context.binding_inventory.bindings
    scope = context.binding_inventory.scope(usage_node)
    while scope is not None and scope is not tree:
        if root in bindings.get(scope, {}):
            return False
        scope = context.binding_inventory.scope(scope)
    return scope is tree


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
    return _SourceLayout(
        stripped=stripped,
        lines=lines,
        line_starts=tuple(line_starts),
        comment_offsets=tuple(comments),
    )


def _node_offsets(node: ast.expr | ast.stmt, layout: _SourceLayout) -> _SpanOffsets | None:
    end_lineno = node.end_lineno
    end_col_offset = node.end_col_offset
    if end_lineno is None or end_col_offset is None or node.lineno < 1 or end_lineno > len(layout.lines):
        return None
    start_line_bytes = layout.lines[node.lineno - 1].encode("utf-8")
    end_line_bytes = layout.lines[end_lineno - 1].encode("utf-8")
    if (
        node.col_offset < 0
        or end_col_offset < 0
        or node.col_offset > len(start_line_bytes)
        or end_col_offset > len(end_line_bytes)
    ):
        return None
    try:
        start_col = len(start_line_bytes[: node.col_offset].decode("utf-8"))
        end_col = len(end_line_bytes[:end_col_offset].decode("utf-8"))
    except UnicodeDecodeError:
        return None
    start = layout.line_starts[node.lineno - 1] + start_col
    end = layout.line_starts[end_lineno - 1] + end_col
    return _SpanOffsets(start=start, end=end) if end >= start else None


def _node_segment(node: ast.expr | ast.stmt, layout: _SourceLayout) -> str | None:
    offsets = _node_offsets(node, layout)
    return None if offsets is None else layout.stripped[offsets.start : offsets.end]


def _replace_node_checked(node: ast.expr | ast.stmt, replacement: str, layout: _SourceLayout) -> TextEdit | None:
    end_lineno = node.end_lineno
    end_col_offset = node.end_col_offset
    offsets = _node_offsets(node, layout)
    if (
        end_lineno is None
        or end_col_offset is None
        or offsets is None
        or any(offsets.start <= comment_offset < offsets.end for comment_offset in layout.comment_offsets)
        or _adjacent_to_identifier(offsets, layout.stripped)
    ):
        return None
    return TextEdit(node.lineno, node.col_offset + 1, end_lineno, end_col_offset + 1, replacement)


def _adjacent_to_identifier(offsets: _SpanOffsets, stripped: str) -> bool:
    if offsets.start > 0:
        before = stripped[offsets.start - 1]
        if before.isalnum() or before == "_":
            return True
    if offsets.end < len(stripped):
        after = stripped[offsets.end]
        if after.isalnum() or after == "_":
            return True
    return False


def _format_augassign_rhs(step: ast.expr, step_text: str) -> str:
    if "\n" not in step_text and "\r" not in step_text:
        return step_text
    try:
        parsed = ast.parse(f"_ += {step_text}")
    except SyntaxError:
        return f"({step_text})"
    match parsed.body:
        case [ast.AugAssign(value=parsed_value)] if ast.dump(parsed_value) == ast.dump(step):
            return step_text
        case _:
            return f"({step_text})"
