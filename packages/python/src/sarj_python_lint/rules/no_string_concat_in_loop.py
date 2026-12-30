from __future__ import annotations

import ast
from bisect import bisect_left
from operator import itemgetter
from typing import TYPE_CHECKING, Final, NamedTuple, TypeGuard, final, override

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
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._copied_accumulator import AccumulatorKind, copied_accumulators
from sarj_python_lint.rules._runtime_names import RuntimeNames


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_RANGE_MAX_ARGS = 3
_COPY_MESSAGES: Final[Mapping[AccumulatorKind, str]] = {
    AccumulatorKind.BYTES: (
        "Growing `bytes` in a loop copies the whole value each time — collect the parts and call "
        '`b"".join(parts)` once, or extend a `bytearray` and call `bytes()` once after the loop.'
    ),
    AccumulatorKind.DICT: (
        "Rebuilding a dict in a loop to add to it copies every item each time — assign the item or call `update`."
    ),
    AccumulatorKind.LIST: (
        "Rebuilding a list in a loop to add to it copies every element each time — use `append` or `extend`."
    ),
    AccumulatorKind.TUPLE: (
        "Growing a tuple in a loop copies every element each time — append to a list and call `tuple()` once "
        "after the loop."
    ),
}


class _StringStateEvent(NamedTuple):
    line: int
    target: str
    is_string: bool


def _src(node: ast.expr) -> str:
    match node:
        case ast.Name():
            return node.id
        case ast.Attribute() if isinstance(node.value, (ast.Name, ast.Attribute)):
            return f"{_src(node.value)}.{node.attr}"
        case _:
            pass
    return ast.unparse(node)


@final
class NoStringConcatInLoop(Rule):
    id: str = "no-string-concat-in-loop"
    code: str = "SARJ002"
    documentation = RuleDocumentation(
        summary="Avoid growing a string, bytes, tuple, list or dict in a loop by copying it on every iteration.",
        rationale="Each iteration can copy everything collected so far, so the work grows with the square of the number of items.",
        remediation="Strings: collect fragments and join once, or use `io.StringIO` when incremental writes are required. Bytes: join the parts once, or extend a `bytearray` and call `bytes()` once after the loop. Lists: `append` or `extend`. Tuples: append to a list and call `tuple()` once after the loop. Dicts: assign the item or call `update`.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.SAFE,
        aliases=("inefficient-string-concat-in-loop",),
        limitations=(
            "Autofix only handles a private nested ordinary synchronous nongenerator helper with closed direct callers, no known frame/metadata capabilities or comments, and exactly empty-string initialization, one literal loop, and return. The loop must append its exact-string item to that accumulator and contain at least two nonempty string literals; existing names, loop order, and fresh final-string identity are preserved with list append and join.",
            "Containing callables must also be ordinary synchronous nongenerators with proven inert execution; unknown callouts, properties, overloads, reachable frame-exporting exceptions, and helper references crossing additional function, class, lambda, or comprehension scopes prevent fixes.",
            "The rule requires syntax that establishes string-like growth and excludes generated files.",
            "Subscript targets, per-iteration reinitialization, and intermediate values consumed by the loop are excluded.",
            "Bytes, tuple, list and dict copies are warnings without an autofix. They need a local name whose every earlier binding proves the type; attributes, subscripts, sets and values prepended to a list or tuple are not reported.",
            "A copied accumulator stays silent when the loop binds it in another way or when another use in the loop could keep the old object or needs its exact type. Length checks, truth tests and statements that leave the loop are allowed; lists, tuples and dicts also allow element reads and membership (not tuple slices).",
            "Copies in a loop with a small literal bound, a value added only while the accumulator is empty, and dict keys that do not change between iterations are not reported.",
            "Single-iteration range exemptions require a proven native range callable and literal signed integer bounds; shadowed callables do not prove an iteration count.",
        ),
        examples={
            "string-growth-in-loop": RuleExample(
                title="String accumulator grown on every iteration",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": 'def render(items):\n    result = ""\n    for item in items:\n        result += str(item)\n    return result\n'
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
            ),
            "join-string-fragments": RuleExample(
                title="Fragments joined after the loop",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/render.py": 'def render(items):\n    return "".join(str(item) for item in items)\n'},
                focus_path="app/render.py",
                expected_count=0,
                public=True,
            ),
            "fstring-growth-in-loop": RuleExample(
                title="F-string replacement repeatedly grows the accumulator",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": 'def render(items):\n    result = ""\n    for item in items:\n        result = f"{result}{item}"\n    return result\n'
                },
                focus_path="app/render.py",
                expected_count=1,
                public=True,
                scenario="fstring-growth",
            ),
            "joined-fstring-fragments": RuleExample(
                title="Join rendered fragments after collecting them",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/render.py": 'def render(items):\n    return "".join(f"{item}" for item in items)\n'},
                focus_path="app/render.py",
                expected_count=0,
                public=True,
                scenario="fstring-growth",
            ),
            "bytes-growth-in-loop": RuleExample(
                title="Audio bytes copied for every frame",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/audio.py": 'def collect(frames):\n    audio = b""\n    for frame in frames:\n        audio += frame.payload\n    return audio\n'
                },
                focus_path="app/audio.py",
                expected_count=1,
            ),
            "bytearray-extended-in-loop": RuleExample(
                title="Audio frames extend a bytearray",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/audio.py": "def collect(frames):\n    audio = bytearray()\n    for frame in frames:\n        audio += frame.payload\n    return bytes(audio)\n"
                },
                focus_path="app/audio.py",
                expected_count=0,
            ),
            "list-copied-in-loop": RuleExample(
                title="List copied to add one element",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/turns.py": "def without_repeats(turns):\n    kept = []\n    for turn in turns:\n        if not kept or kept[-1] != turn:\n            kept = [*kept, turn]\n    return kept\n"
                },
                focus_path="app/turns.py",
                expected_count=1,
            ),
            "list-appended-in-loop": RuleExample(
                title="Element appended to the same list",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/turns.py": "def without_repeats(turns):\n    kept = []\n    for turn in turns:\n        if not kept or kept[-1] != turn:\n            kept.append(turn)\n    return kept\n"
                },
                focus_path="app/turns.py",
                expected_count=0,
            ),
            "safe-autofix": RuleExample(
                title="A closed literal loop collects fragments and joins once",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/render.py": "def render():\n    def _render():\n        result = ''\n        for item in ('a', 'b'):\n            result += item\n        return result\n    return _render()\n"
                },
                fixed_files={
                    "app/render.py": "def render():\n    def _render():\n        result = []\n        for item in ('a', 'b'):\n            result.append(item)\n        return ''.join(result)\n    return _render()\n"
                },
                focus_path="app/render.py",
                expected_count=1,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        source = context.source
        if (
            context.generated
            or not any(token in source for token in "+{*|")
            or ("for" not in source and "while" not in source)
        ):
            return []
        tree = context.tree
        if tree is None:
            return []
        visitor = _ConcatVisitor(context)
        visitor.visit(tree)
        strings = [
            Diagnostic(
                path=path,
                line=node.lineno,
                col=node.col_offset + 1,
                code=self.code,
                message=(
                    "Repeated immutable-string growth in a loop can become quadratic — collect fragments and join "
                    "once, or use `io.StringIO`."
                ),
            )
            for node in visitor.hits
        ]
        copies = [
            Diagnostic(
                path=path,
                line=copied.statement.lineno,
                col=copied.statement.col_offset + 1,
                code=self.code,
                message=_COPY_MESSAGES[copied.kind],
                severity=Severity.WARNING,
            )
            for copied in copied_accumulators(context, visitor.assignments)
        ]
        return [*strings, *copies]


class _ConcatVisitor(ast.NodeVisitor):
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._loop_depth: int = 0
        self._loop_reassigns: list[dict[str, list[int]]] = []
        self._loop_reads: list[frozenset[str]] = []
        self._loop_reported: list[set[str]] = []
        self._while_probe_names: list[frozenset[str]] = []
        self._class_string_attrs: list[frozenset[str]] = [frozenset()]
        self._functions: list[ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda] = []
        self._assignment_events: dict[ast.FunctionDef | ast.AsyncFunctionDef, dict[str, list[_StringStateEvent]]] = {}
        self.hits: list[ast.AugAssign | ast.Assign] = []
        self.assignments: list[ast.AugAssign | ast.Assign] = []

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        if self._loop_depth:
            self.assignments.append(node)
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if self._loop_depth:
            self.assignments.append(node)
        self.generic_visit(node)

    @override
    def generic_visit(self, node: ast.AST) -> None:
        match node:
            case ast.ClassDef():
                self._class_string_attrs.append(_class_string_attributes(node))
                super().generic_visit(node)
                self._class_string_attrs.pop()
                return
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                saved_depth = self._loop_depth
                saved_probes = self._while_probe_names
                saved_reads = self._loop_reads
                self._loop_depth = 0
                self._while_probe_names = []
                self._loop_reads = []
                self._functions.append(node)
                super().generic_visit(node)
                self._functions.pop()
                self._loop_depth = saved_depth
                self._while_probe_names = saved_probes
                self._loop_reads = saved_reads
                return
            case ast.For() | ast.AsyncFor() | ast.While():
                self._visit_loop(node)
                return
            case _:
                pass
        if (
            self._loop_depth
            and self._is_in_loop_concat(node)
            and not self._is_loop_local_target(node)
            and not self._is_probe_target(node)
        ):
            target = _src(self._accumulation_target(node))
            if target not in self._loop_reported[-1]:
                self._loop_reported[-1].add(target)
                self.hits.append(node)
        super().generic_visit(node)

    def _visit_loop(self, node: ast.For | ast.AsyncFor | ast.While) -> None:
        for expression in _loop_header_expressions(node):
            self.visit(expression)
        bounded = _loop_runs_at_most_once(node, self._context)
        if not bounded:
            self._loop_depth += 1
            self._loop_reassigns.append(_loop_local_reassignments(node))
            self._loop_reads.append(_loop_read_names(node))
            self._loop_reported.append(set())
            if isinstance(node, ast.While):
                self._while_probe_names.append(frozenset(_test_names(node.test)))
        for statement in node.body:
            self.visit(statement)
        if not bounded:
            if isinstance(node, ast.While):
                self._while_probe_names.pop()
            self._loop_reads.pop()
            self._loop_reassigns.pop()
            self._loop_reported.pop()
            self._loop_depth -= 1
        for statement in node.orelse:
            self.visit(statement)

    def _is_probe_target(self, node: ast.AugAssign | ast.Assign) -> bool:
        target_src = _src(self._accumulation_target(node))
        if any(target_src in names for names in self._while_probe_names):
            return True
        return bool(self._loop_reads) and target_src in self._loop_reads[-1]

    def _is_loop_local_target(self, node: ast.AugAssign | ast.Assign) -> bool:
        target = self._accumulation_target(node)
        rebinds = self._loop_reassigns[-1].get(_src(target), ())
        return bool(rebinds)

    def _accumulation_target(self, node: ast.AugAssign | ast.Assign) -> ast.expr:
        if isinstance(node, ast.AugAssign):
            return node.target
        for target in node.targets:
            if self._is_self_add_growth(target, node.value):
                return target
        return node.targets[0]

    def _is_in_loop_concat(self, node: ast.AST) -> TypeGuard[ast.AugAssign | ast.Assign]:
        match node:
            case ast.AugAssign():
                return isinstance(node.op, ast.Add) and self._is_string_growth(node.target, node.value)
            case ast.Assign():
                return any(self._is_self_add_growth(target, node.value) for target in node.targets)
            case _:
                pass
        return False

    def _is_self_add_growth(self, target: ast.expr, value: ast.expr) -> bool:
        if isinstance(value, ast.JoinedStr):
            return any(
                isinstance(part, ast.FormattedValue) and _src(part.value) == _src(target) for part in value.values
            ) and self._is_string_growth(target, value)
        if not isinstance(value, ast.BinOp) or not isinstance(value.op, ast.Add):
            return False
        if not _add_tree_contains_target(target, value):
            return False
        return self._is_string_growth(target, value)

    def _is_string_growth(self, target: ast.expr, _rhs: ast.expr) -> bool:
        if isinstance(target, ast.Subscript):
            return False
        if _is_definitely_non_string(_rhs):
            return False
        target_name = _src(target)
        if target_name in self._class_string_attrs[-1]:
            return True
        return self._target_is_string_before(target_name, target.lineno)

    def _target_is_string_before(self, target_name: str, line: int) -> bool:
        if not self._functions or isinstance(func := self._functions[-1], ast.Lambda):
            return False
        events: dict[str, list[_StringStateEvent]] | None = self._assignment_events.get(func)
        if events is None:
            events = {}
            for event in sorted(_assignment_states(func), key=itemgetter(0)):
                events.setdefault(event.target, []).append(event)
            self._assignment_events[func] = events
        assignments = events.get(target_name, ())
        position = bisect_left(assignments, line, key=itemgetter(0))
        return assignments[position - 1].is_string if position else _parameter_string_state(func, target_name)


def _is_definitely_non_string(value: ast.expr) -> bool:
    if isinstance(value, ast.Constant):
        return not isinstance(value.value, str)
    return (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id in {"bool", "float", "int", "len"}
    )


def _loop_header_expressions(node: ast.For | ast.AsyncFor | ast.While) -> tuple[ast.expr, ...]:
    if isinstance(node, (ast.For, ast.AsyncFor)):
        return (node.target, node.iter)
    return (node.test,)


def _loop_runs_at_most_once(node: ast.For | ast.AsyncFor | ast.While, context: PythonFileContext) -> bool:
    if isinstance(node, (ast.For, ast.AsyncFor)):
        if isinstance(node.iter, (ast.List, ast.Tuple, ast.Set)):
            return len(node.iter.elts) <= 1 and not any(isinstance(item, ast.Starred) for item in node.iter.elts)
        if isinstance(node.iter, ast.Call) and _range_cardinality_at_most_one(node.iter):
            return RuntimeNames(context).qualified(node.iter.func) == "builtins.range"
    return (
        bool(node.body)
        and isinstance(node.body[-1], ast.Break)
        and not any(isinstance(inner, ast.Continue) for statement in node.body[:-1] for inner in walk(statement))
    )


def _range_cardinality_at_most_one(call: ast.Call) -> bool:
    if call.keywords or not 1 <= len(call.args) <= _RANGE_MAX_ARGS:
        return False
    values: list[int] = []
    for argument in call.args:
        match argument:
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)):
                values.append(-value)
            case (
                ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=int() as value))
                | ast.Constant(value=int() as value)
            ):
                values.append(value)
            case _:
                return False
    try:
        sequence = range(*values)
    except ValueError:
        return False
    return sequence.start + sequence.step not in sequence


def _parameter_string_state(func: ast.FunctionDef | ast.AsyncFunctionDef, target_name: str) -> bool:
    arguments = (*func.args.posonlyargs, *func.args.args, *func.args.kwonlyargs)
    return any(argument.arg == target_name and _annotation_is_str(argument.annotation) for argument in arguments)


def _assignment_states(func: ast.FunctionDef | ast.AsyncFunctionDef) -> list[_StringStateEvent]:
    events: list[_StringStateEvent] = []
    for statement in func.body:
        _collect_assignment_states(statement, events)
    return events


def _collect_assignment_states(node: ast.AST, events: list[_StringStateEvent]) -> None:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
        return
    match node:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                events.extend(
                    _StringStateEvent(bound.lineno, _src(bound), _looks_like_string(value))
                    for bound in _iter_binding_targets(target)
                    if not _is_accumulation_assign(bound, value)
                )
        case ast.AnnAssign(target=target, annotation=annotation, value=value):
            if isinstance(target, (ast.Name, ast.Attribute)) and value is not None:
                events.append(_StringStateEvent(target.lineno, _src(target), _annotation_is_str(annotation)))
        case ast.NamedExpr(target=target, value=value):
            events.append(_StringStateEvent(target.lineno, _src(target), _looks_like_string(value)))
        case _:
            pass
    for child in children(node):
        _collect_assignment_states(child, events)


def _class_string_attributes(node: ast.ClassDef) -> frozenset[str]:
    states: dict[str, list[bool]] = {}
    for statement in node.body:
        _collect_class_attr_states(statement, states)
    return frozenset(name for name, evidence in states.items() if evidence and all(evidence))


def _collect_class_attr_states(node: ast.AST, states: dict[str, list[bool]]) -> None:
    if isinstance(node, ast.ClassDef):
        return
    match node:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                if isinstance(target, ast.Attribute) and _src(target).startswith("self."):
                    states.setdefault(_src(target), []).append(_looks_like_string(value))
        case ast.AnnAssign(target=ast.Attribute() as target, annotation=annotation):
            if _src(target).startswith("self."):
                states.setdefault(_src(target), []).append(_annotation_is_str(annotation))
        case _:
            pass
    for child in children(node):
        _collect_class_attr_states(child, states)


def _test_names(test: ast.expr) -> set[str]:
    return {_src(n) for n in walk(test) if isinstance(n, (ast.Name, ast.Attribute))}


def _loop_read_names(loop: ast.For | ast.AsyncFor | ast.While) -> frozenset[str]:
    reads: set[str] = set()
    stack: list[ast.AST] = list(loop.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if _schedule_accumulation_reads(node, stack):
            continue
        stack.extend(children(node))
        if isinstance(node, (ast.Name, ast.Attribute)) and isinstance(node.ctx, ast.Load):
            reads.add(_src(node))
    return frozenset(reads)


def _loop_local_reassignments(loop: ast.For | ast.AsyncFor | ast.While) -> dict[str, list[int]]:
    reassigns: dict[str, list[int]] = {}
    for stmt in loop.body:
        match stmt:
            case ast.Assign(targets=targets, value=value):
                _collect_assignment_rebindings(targets, value, reassigns)
            case ast.AnnAssign(target=target, value=value) if value is not None:
                if not _is_accumulation_assign(target, value):
                    reassigns.setdefault(_src(target), []).append(target.lineno)
            case _:
                pass
    return reassigns


def _iter_binding_targets(target: ast.expr) -> Iterator[ast.Name | ast.Attribute]:
    match target:
        case ast.Tuple() | ast.List():
            for elt in target.elts:
                yield from _iter_binding_targets(elt)
        case ast.Starred(value=value):
            yield from _iter_binding_targets(value)
        case ast.Name() | ast.Attribute():
            yield target
        case _:
            pass


def _is_accumulation_assign(target: ast.expr, value: ast.expr) -> bool:
    match value:
        case ast.JoinedStr():
            return any(
                isinstance(part, ast.FormattedValue) and _src(part.value) == _src(target) for part in value.values
            )
        case ast.BinOp() if isinstance(value.op, ast.Add):
            return _add_tree_contains_target(target, value)
        case _:
            pass
    return False


def _add_tree_contains_target(target: ast.expr, value: ast.expr) -> bool:
    target_src = _src(target)
    return any(_src(node) == target_src for node in walk(value) if isinstance(node, (ast.Name, ast.Attribute)))


def _schedule_accumulation_reads(node: ast.AST, stack: list[ast.AST]) -> bool:
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        if _schedule_formatted_reads(node, target, stack):
            return True
        if _is_accumulation_assign(target, node.value) and isinstance(node.value, ast.BinOp):
            other = _other_add_operand(target, node.value)
            if other is not None:
                stack.append(other)
            return True
    return False


def _other_add_operand(target: ast.expr, binop: ast.BinOp) -> ast.expr | None:
    target_src = _src(target)
    if _src(binop.left) == target_src:
        return binop.right
    if _src(binop.right) == target_src:
        return binop.left
    return None


def _annotation_is_str(annotation: ast.expr | None) -> bool:
    match annotation:
        case ast.Name():
            return annotation.id == "str"
        case ast.Attribute():
            return (
                isinstance(annotation.value, ast.Name)
                and annotation.value.id == "builtins"
                and annotation.attr == "str"
            )
        case _:
            pass
    if not isinstance(annotation, ast.Subscript):
        return False
    wrapper = annotation.value
    name = wrapper.id if isinstance(wrapper, ast.Name) else wrapper.attr if isinstance(wrapper, ast.Attribute) else ""
    if name not in {"Annotated", "Final"}:
        return False
    first = annotation.slice.elts[0] if isinstance(annotation.slice, ast.Tuple) else annotation.slice
    return _annotation_is_str(first)


def _looks_like_string(node: ast.AST) -> bool:
    match node:
        case ast.Constant(value=str()) | ast.JoinedStr():
            return True
        case ast.NamedExpr(value=value):
            return _looks_like_string(value)
        case ast.IfExp(body=body, orelse=orelse):
            return _looks_like_string(body) and _looks_like_string(orelse)
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            return _looks_like_string(left) or _looks_like_string(right)
        case ast.BinOp(left=left, op=ast.Mod()):
            return _looks_like_string(left)
        case _:
            return False


def _collect_assignment_rebindings(
    targets: Sequence[ast.expr], value: ast.expr, reassigns: dict[str, list[int]]
) -> None:
    for target in targets:
        for bound in _iter_binding_targets(target):
            if not _is_accumulation_assign(bound, value):
                reassigns.setdefault(_src(bound), []).append(bound.lineno)


def _schedule_formatted_reads(node: ast.Assign, target: ast.expr, stack: list[ast.AST]) -> bool:
    if isinstance(node.value, ast.JoinedStr) and any(
        isinstance(part, ast.FormattedValue) and _src(part.value) == _src(target) for part in node.value.values
    ):
        stack.extend(
            part.value
            for part in node.value.values
            if isinstance(part, ast.FormattedValue) and _src(part.value) != _src(target)
        )
        return True
    return False
