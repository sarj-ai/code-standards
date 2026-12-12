from __future__ import annotations

import ast
from enum import StrEnum
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext

_BAD = "def group(rows):\n    groups = {}\n    for key, value in rows:\n        groups.setdefault(key, []).append(value)\n    return dict(groups)\n"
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
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks fresh function-local empty dict literals whose stable binding is used for loop-local grouping or counting and read-only items/keys/values or native len/dict calls.",
            "Chained setdefault(key, []).append(value) is an error. Split list-bucket updates, setdefault(key, set()) / setdefault(key, {}) grouping, and counts[k] = counts.get(k, 0) + step frequency accumulation are warnings. Extra bucket reads, including in nested scopes, and rebinding abstain.",
            "Returned dictionaries, indexing, get/membership probes, aliases, captures, rebinding and opaque escapes abstain because defaultdict/Counter can change missing-key and concrete-type behavior. Nonempty defaults, custom mappings, grouping outside loops and loop else suites remain allowed.",
            "One finding is emitted per local accumulator. Cardinality and repeated-key frequency are not inferred; this is an organization grouping policy rather than a guaranteed speedup. Tests remain in scope; generated or malformed sources are excluded. No automatic rewrite changes mapping behavior.",
        ),
        examples={
            "list-grouping": RuleExample(
                title="A loop repeats the list default",
                outcome=ExampleOutcome.MATCH,
                files={"app/group.py": _BAD},
                focus_path="app/group.py",
                expected_count=1,
                public=True,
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
        if "setdefault" in context.symbol_source:
            self._collect_setdefault_findings(context, facts, findings, reported)
        if "get" in context.symbol_source:
            self._collect_counter_findings(context, facts, findings, reported)
        return sorted(findings, key=lambda item: (item.line, item.col))

    def _collect_setdefault_findings(
        self,
        context: PythonFileContext,
        facts: AnnotationOrigins,
        findings: list[Diagnostic],
        reported: set[ast.AST],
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
                findings.append(
                    Diagnostic(
                        context.path,
                        anchor.lineno,
                        anchor.col_offset + 1,
                        self.code,
                        _grouping_message(factory_kind),
                        severity=Severity.ERROR if is_blocking else Severity.WARNING,
                    )
                )

    def _collect_counter_findings(
        self,
        context: PythonFileContext,
        facts: AnnotationOrigins,
        findings: list[Diagnostic],
        reported: set[ast.AST],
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
                findings.append(
                    Diagnostic(
                        context.path,
                        assignment.lineno,
                        assignment.col_offset + 1,
                        self.code,
                        _counter_message(counter_kind),
                        severity=Severity.WARNING,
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
    match key:
        case ast.Starred():
            return None
        case _:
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
