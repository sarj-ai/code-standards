import ast
from collections.abc import Iterator
import re
from typing import TYPE_CHECKING, Final, final, override

from sarj_python_lint._fixes import python_source_hash
from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    DiagnosticSeverity,
    ExampleOutcome,
    Fix,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    TextEdit,
)
from sarj_python_lint.rules._ast_index import children, walk
from sarj_python_lint.rules._ast_names import expression_root
from sarj_python_lint.rules._binding_inventory import binding_names
from sarj_python_lint.rules._closed_helpers import dynamic_namespace
from sarj_python_lint.rules._loop_grouping import LoopGroupingScan
from sarj_python_lint.rules._own_item_search import first_answer, own_item_searches
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._rebuilt_set_ops import iterator_parameters, rebuilt_set_operations, target_names
from sarj_python_lint.rules._runtime_names import RuntimeNames
from sarj_python_lint.rules._sequence_param_lookups import (
    ModuleScalarAlias,
    ModuleSmallInt,
    module_scalar_aliases,
    module_small_ints,
    sequence_param_lookups,
)


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext


type _Loop = ast.For | ast.AsyncFor | ast.While
type _GroupingOutput = ast.ListComp | ast.SetComp | ast.DictComp

_SMALL_ITERATION: Final = 8
_SEQUENCE_BUILDERS: Final = frozenset({"list", "sorted", "tuple"})
_CONTAINER_BUILDERS: Final = _SEQUENCE_BUILDERS | {"frozenset", "set"}
_ITEM_SEARCH: Final = re.compile(r"\.(?:count|index)\(")
_REBUILT_TEST: Final = re.compile(r"\bin[\s(]+(?:frozenset|list|set|sorted|tuple)\(")
_GROWTH_METHODS: Final = frozenset({"append", "extend", "insert"})
_SCAN_METHODS: Final = frozenset({"count", "index"})
_NESTED_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_EXITS: Final = (ast.Return, ast.Raise, ast.Break)

_BAD_EXAMPLE = """\
def allowed(items: list[str], names: list[str]) -> list[str]:
    known = [name.lower() for name in names]
    return [item for item in items if item in known]
"""
_GOOD_EXAMPLE = """\
def allowed(items: list[str], names: list[str]) -> list[str]:
    known = {name.lower() for name in names}
    return [item for item in items if item in known]
"""
_COUNT_EXAMPLE = """\
def duplicates(names: list[str]) -> list[str]:
    seen = list(names)
    return [name for name in seen if seen.count(name) > 1]
"""
_SMALL_LOOP_EXAMPLE = """\
def tagged(names: list[str]) -> list[str]:
    known = [name.lower() for name in names]
    return [tag for tag in ("a", "b") if tag in known]
"""
_POP_ZERO_EXAMPLE = """\
def drain(items: list[str]) -> list[str]:
    queue = list(items)
    out: list[str] = []
    while queue:
        out.append(queue.pop(0))
    return out
"""
_DEQUE_POPLEFT_EXAMPLE = """\
from collections import deque


def drain(items: list[str]) -> list[str]:
    queue = deque(items)
    out: list[str] = []
    while queue:
        out.append(queue.popleft())
    return out
"""
_DRAIN = """\
def send(items: list[str]) -> None:
    queue = list(items)
    while queue:
        item = queue.pop(0)
        print(item)
"""
_POP_LAST = """\
def send(items: list[str]) -> None:
    queue = list(items)
    queue.reverse()
    while queue:
        item = queue.pop()
        print(item)
"""
_OWN_COUNT_EXAMPLE = """\
def duplicates(names: tuple[str, ...]) -> set[str]:
    return {name for name in names if names.count(name) > 1}
"""
_OWN_COUNT_GOOD_EXAMPLE = """\
from collections import Counter


def duplicates(names: tuple[str, ...]) -> set[str]:
    return {name for name, count in Counter(names).items() if count > 1}
"""
_REMOVE_EXAMPLE = """\
def without(items: list[str], drop: list[str]) -> list[str]:
    remaining = list(items)
    for item in drop:
        remaining.remove(item)
    return remaining
"""
_REMOVE_GOOD_EXAMPLE = """\
def without(items: list[str], drop: list[str]) -> list[str]:
    drop_set = frozenset(drop)
    return [item for item in items if item not in drop_set]
"""
_REBUILT_SET_EXAMPLE = """\
def allowed(items: list[str], names: list[str]) -> list[str]:
    return [item for item in items if item in set(names)]
"""
_REBUILT_SET_OP_EXAMPLE = """\
def all_known(items: list[Item], names: list[str]) -> bool:
    return all(item.tags <= set(names) for item in items)
"""
_REBUILT_SET_OP_GOOD_EXAMPLE = """\
def all_known(items: list[Item], names: list[str]) -> bool:
    allowed = set(names)
    return all(item.tags <= allowed for item in items)
"""
_SEQ_PARAM_EXAMPLE = """\
from collections.abc import Sequence


def allowed(items: Sequence[str], names: Sequence[str]) -> list[str]:
    return [item for item in items if item in names]
"""
_SEQ_PARAM_GOOD_EXAMPLE = """\
from collections.abc import Sequence


def allowed(items: Sequence[str], names: Sequence[str]) -> list[str]:
    known = frozenset(names)
    return [item for item in items if item in known]
"""
_GROUPING_EXAMPLE = """\
def totals(orders: list[Order], customers: list[Customer]) -> dict[str, int]:
    found: dict[str, int] = {}
    for customer in customers:
        own = [order for order in orders if order.customer_id == customer.id]
        found[customer.id] = sum(order.amount for order in own)
    return found
"""
_GROUPING_GOOD_EXAMPLE = """\
from collections import defaultdict


def totals(orders: list[Order], customers: list[Customer]) -> dict[str, int]:
    by_customer: defaultdict[str, list[Order]] = defaultdict(list)
    for order in orders:
        by_customer[order.customer_id].append(order)
    return {customer.id: sum(order.amount for order in by_customer[customer.id]) for customer in customers}
"""


@final
class NoQuadraticLookupInLoop(Rule):
    id = "no-quadratic-lookup-in-loop"
    code = "SARJ657"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Hoist repeated list or tuple lookups out of loops into a set or dict.",
        rationale=(
            "`x in items`, `items.index(x)`, `items.count(x)`, `items.remove(x)`, `items.pop(0)` and `del items[0]` "
            "scan or shift a list or tuple linearly. Inside a loop or comprehension over another collection that work "
            "runs on every iteration, turning a join, filter, worklist drain or duplicate check into O(n*m) or O(n^2) work. "
            "`x in set(items)` inside the loop is no better: it copies the whole collection before each test. "
            "A sort also evaluates its key once per item, so a linear search in the key can dominate the sort."
        ),
        remediation=(
            "Build a `set`/`frozenset` once for membership, a `dict` index for positions or keyed lookups, a "
            "`collections.Counter` for counts, `collections.deque.popleft()` for FIFO draining (instead of `.pop(0)` or "
            "`del items[0]`), or a single-pass comprehension/filter instead of repeated `.remove()`; `dict.fromkeys()` "
            "keeps first-seen order. For a sort key, use `setdefault` to record the first position of each "
            "hashable value and preserve any fallback for missing values."
        ),
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            (
                "For a direct `in` / `not in`, the container must be a local name whose every binding in the enclosing function "
                "is a list comprehension, a `list()`/`tuple()`/`sorted()` call, a display with a starred element, or a "
                "list literal grown with `append`/`extend`/`insert`/`+=`. A full slice or `.copy()` of an un-rebound "
                "parameter annotated `list` or `list[...]` also counts as a list. For O(n) list operations (`.pop(0)`, "
                "`del items[0]`, `.remove()`, `.index()`, `.count()`), un-rebound parameters explicitly annotated "
                "`list` or `list[...]` are also checked."
            ),
            (
                "A loop that searches the sequence it iterates for the current item, `names.count(name)` or "
                "`names.index(name)` in a loop over `names`, needs no such proof and is a warning. The sequence may be "
                "any plain name or attribute, directly or inside `enumerate()`, `reversed()`, `sorted()`, `set()`, "
                "`frozenset()`, `list()` or `tuple()`. The loop is not reported when it rebinds the item or changes "
                "the sequence, when the sequence is a small literal, or when the search is discarded, awaited or runs once: "
                "in a branch that leaves the loop, an assert message or `next(<generator>)`. "
                "The type is not resolved, so a class whose `index()` is a dict lookup is reported too."
            ),
            (
                "Loops and comprehensions whose every iteration source is a literal display or `range()` of at most "
                "eight items, loops that rebind the container, and lookups evaluated by a `return` or `raise` that "
                "leaves the loop are not reported."
            ),
            (
                "A container rebuilt for each `in` / `not in` test is reported when a one-argument builtin `set()`, "
                "`frozenset()`, `list()`, `tuple()` or `sorted()` call copies a named parameter that is never rebound, "
                "or a local list or tuple that qualifies for a direct test. Any other use of that name inside the "
                "loop, such as a mutation or a call that receives it, keeps the lookup unreported."
            ),
            (
                "Rebuilding a one-argument builtin `set()` or `frozenset()` inside a loop for a read-only set "
                "operation (`&`, `-`, `|`, `^`), set comparison (`<=`, `<`, `>=`, `>`, `==`, `!=`), or set method "
                "(`issubset`, `issuperset`, `isdisjoint`, `intersection`, `difference`, `symmetric_difference`, "
                "`union`) is a warning without an autofix. The argument must be a proven local sequence or an "
                "un-rebound parameter not annotated as an iterator or generator, never directly aliased in the "
                "function and only read safely in the loop; branches that unconditionally leave the loop and small "
                "literals are excluded."
            ),
            (
                "Membership tests (`in` / `not in`) inside a loop or comprehension against an un-rebound parameter "
                "annotated as `list[T]`, `Sequence[T]`, `MutableSequence[T]`, or variable-length `tuple[T, ...]` "
                "(optionally wrapped in `Annotated` or `| None` / `Optional`) emit a warning without an autofix when "
                "`T` is a proven-hashable unbounded value type (`str`, `int`, `bytes`, `float`, `Path`/`PurePath`, "
                "`UUID`, `Decimal`, `date`/`datetime`/`time`/`timedelta`, `IPv4`/`IPv6` addresses/networks, tuples or "
                "unions of those, or same-module `NewType`/`type` aliases of those). Enum and user-class element "
                "types, fixed-length tuples, mutated or aliased mutable sequence parameters, length-guarded parameters "
                "(at most 8 items), small loops, and branches that unconditionally leave the loop are excluded."
            ),
            (
                "Sort warnings cover builtin `sorted()` and `.sort()` on a known list. The key must be a bound "
                "`.index` method or a lambda searching for its item, an attribute or a subscript, optionally "
                "converted with builtin `str()`. The search can also be a tuple element or a conditional branch. "
                "The ranking must be a list comprehension, a grown or unpacked list, an unpacked tuple, a builtin "
                "sequence copy of a parameter, or a parameter annotated as a list, variable-length tuple or standard "
                "`Sequence`. Skip rebound rankings and single-loop comprehensions over known small displays or ranges. "
                "Custom sequences may implement a faster `index()`."
            ),
            (
                "A `for` statement that assigns `[row for row in rows if row.key == group.key]` for each of its items is "
                "a warning. The rows must be a local list, an awaited `fetchall()` or a name annotated as a list, "
                "variable-length tuple or `Sequence`, and the loop must run over a collection whose size follows the "
                "data, such as an annotated parameter or a comprehension. Loops over an enum class or a constant, "
                "filters with a second condition, loops that always leave after one group, and loops that use the rows "
                "elsewhere or assign the key are not reported. Changes made inside a called function are not seen: "
                "keep the filter when the loop changes the rows or their keys that way."
            ),
            (
                "The safe fix reverses a private list copy once and pops from the end. Each item is removed in the "
                "original order, at the same point in the loop. Queues that grow, escape or have other uses need review."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "membership-in-list-inside-comprehension": RuleExample(
                title="A list built once is scanned for every item",
                outcome=ExampleOutcome.MATCH,
                files={"app/allowed.py": _BAD_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=1,
                public=True,
            ),
            "membership-in-set-inside-comprehension": RuleExample(
                title="A set built once answers each membership test in constant time",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/allowed.py": _GOOD_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=0,
                public=True,
            ),
            "set-rebuilt-inside-comprehension": RuleExample(
                title="Building the set inside the condition copies the list for every item",
                outcome=ExampleOutcome.MATCH,
                files={"app/allowed.py": _REBUILT_SET_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=1,
                scenario="rebuilt",
            ),
            "set-built-before-comprehension": RuleExample(
                title="Building the set once keeps each membership test constant time",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/allowed.py": _GOOD_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=0,
                scenario="rebuilt",
            ),
            "set-rebuilt-in-set-operation": RuleExample(
                title="Building a set inside a comprehension copies the sequence for every item",
                outcome=ExampleOutcome.MATCH,
                files={"app/allowed.py": _REBUILT_SET_OP_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=1,
                scenario="rebuilt-set-op",
            ),
            "set-hoisted-before-set-operation": RuleExample(
                title="Hoisting the set builds it once before the comprehension",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/allowed.py": _REBUILT_SET_OP_GOOD_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=0,
                scenario="rebuilt-set-op",
            ),
            "membership-in-sequence-parameter": RuleExample(
                title="A sequence parameter is scanned linearly on every iteration",
                outcome=ExampleOutcome.MATCH,
                files={"app/allowed.py": _SEQ_PARAM_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=1,
                scenario="sequence-param",
            ),
            "membership-in-hoisted-sequence-parameter": RuleExample(
                title="Converting the sequence parameter once keeps each membership test constant time",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/allowed.py": _SEQ_PARAM_GOOD_EXAMPLE},
                focus_path="app/allowed.py",
                expected_count=0,
                scenario="sequence-param",
            ),
            "count-inside-comprehension": RuleExample(
                title="Counting each item against the whole list is quadratic",
                outcome=ExampleOutcome.MATCH,
                files={"app/duplicates.py": _COUNT_EXAMPLE},
                focus_path="app/duplicates.py",
                expected_count=1,
                scenario="count",
            ),
            "count-of-the-current-item": RuleExample(
                title="A loop counts each of its own items in the sequence it iterates",
                outcome=ExampleOutcome.MATCH,
                files={"app/duplicates.py": _OWN_COUNT_EXAMPLE},
                focus_path="app/duplicates.py",
                expected_count=1,
                scenario="own-item",
            ),
            "counter-of-every-item": RuleExample(
                title="A Counter counts every item in one pass",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/duplicates.py": _OWN_COUNT_GOOD_EXAMPLE},
                focus_path="app/duplicates.py",
                expected_count=0,
                scenario="own-item",
            ),
            "small-literal-iteration": RuleExample(
                title="Iterating a two-item literal scans the list at most twice",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tagged.py": _SMALL_LOOP_EXAMPLE},
                focus_path="app/tagged.py",
                expected_count=0,
                scenario="count",
            ),
            "pop-zero-in-while-loop": RuleExample(
                title="Popping index 0 from a list inside a loop shifts every remaining element",
                outcome=ExampleOutcome.MATCH,
                files={"app/queue.py": _POP_ZERO_EXAMPLE},
                focus_path="app/queue.py",
                expected_count=1,
                scenario="pop-zero",
            ),
            "deque-popleft-in-while-loop": RuleExample(
                title="A deque drains from the left in constant time",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/queue.py": _DEQUE_POPLEFT_EXAMPLE},
                focus_path="app/queue.py",
                expected_count=0,
                scenario="pop-zero",
            ),
            "group-filtered-in-loop": RuleExample(
                title="Each customer filters every order again",
                outcome=ExampleOutcome.MATCH,
                files={"app/totals.py": _GROUPING_EXAMPLE},
                focus_path="app/totals.py",
                expected_count=1,
                scenario="grouping",
            ),
            "group-built-once": RuleExample(
                title="One pass groups the orders by customer",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/totals.py": _GROUPING_GOOD_EXAMPLE},
                focus_path="app/totals.py",
                expected_count=0,
                scenario="grouping",
            ),
            "drain-private-copy": RuleExample(
                title="Draining a private copy shifts all remaining items",
                outcome=ExampleOutcome.MATCH,
                files={"app/send.py": _DRAIN},
                fixed_files={"app/send.py": _POP_LAST},
                focus_path="app/send.py",
                expected_count=1,
                scenario="drain",
            ),
            "pop-from-reversed-copy": RuleExample(
                title="Removing the last item of the reversed copy preserves the original order",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/send.py": _POP_LAST},
                focus_path="app/send.py",
                expected_count=0,
                scenario="drain",
            ),
            "remove-in-loop": RuleExample(
                title="Calling list.remove inside a loop scans and shifts the list on every iteration",
                outcome=ExampleOutcome.MATCH,
                files={"app/filter.py": _REMOVE_EXAMPLE},
                focus_path="app/filter.py",
                expected_count=1,
                scenario="remove",
            ),
            "filter-with-set-instead-of-remove": RuleExample(
                title="Filtering once against a set removes matching items in linear time",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/filter.py": _REMOVE_GOOD_EXAMPLE},
                focus_path="app/filter.py",
                expected_count=0,
                scenario="remove",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or is_test_path(context.path) or is_test_support_path(context.path):
            return []
        sorts = ".index" in context.source and "sort" in context.source and "key" in context.source
        groups = "==" in context.source and "for" in context.source
        set_ops = "set(" in context.source
        membership = any(token in context.source for token in ("in ", "in(", "in\n", "in\r"))
        loops = membership or any(
            token in context.source for token in (".index(", ".count(", ".pop(", ".remove(", "del ")
        )
        if not (sorts or loops or groups or set_ops):
            return []
        names = RuntimeNames(context)
        constants = _small_module_constants(tree)
        scalar_aliases: Mapping[str, ModuleScalarAlias] = module_scalar_aliases(tree, names) if membership else {}
        small_ints: Mapping[str, ModuleSmallInt] = module_small_ints(tree) if membership else {}
        rebuilds = _REBUILT_TEST.search(context.source) is not None
        searches = loops and _ITEM_SEARCH.search(context.source) is not None
        findings: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            scan = _FunctionScan(function, names, constants, rebuilds=rebuilds or set_ops or membership)
            findings.extend(
                self._function_findings(
                    context,
                    scan,
                    loops=loops,
                    searches=searches,
                    sorts=sorts,
                    set_ops=set_ops,
                    param_membership=membership,
                    scalar_aliases=scalar_aliases,
                    small_ints=small_ints,
                )
            )
        if groups:
            findings.extend(_GroupingScan(names).findings())
        return findings

    def _function_findings(
        self,
        context: PythonFileContext,
        scan: _FunctionScan,
        *,
        loops: bool,
        searches: bool,
        sorts: bool,
        set_ops: bool,
        param_membership: bool,
        scalar_aliases: Mapping[str, ModuleScalarAlias],
        small_ints: Mapping[str, ModuleSmallInt],
    ) -> list[Diagnostic]:
        errors: dict[ast.expr, str] = dict(scan.findings()) if loops else {}
        warnings = scan.warnings(
            searches=searches,
            sorts=sorts,
            set_ops=set_ops,
            param_membership=param_membership,
            scalar_aliases=scalar_aliases,
            small_ints=small_ints,
        )
        return [
            *(self._finding(context, node, message, Severity.ERROR) for node, message in errors.items()),
            *(
                self._finding(context, node, message, Severity.WARNING)
                for node, message in warnings.items()
                if node not in errors
            ),
        ]

    def _finding(
        self, context: PythonFileContext, node: ast.expr, message: str, severity: DiagnosticSeverity
    ) -> Diagnostic:
        return Diagnostic(
            context.path,
            node.lineno,
            node.col_offset + 1,
            self.code,
            message,
            severity=severity,
            fixes=_drain_fix(context, node),
        )


def _drain_fix(context: PythonFileContext, node: ast.expr) -> tuple[Fix, ...]:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=name) as receiver, attr="pop")) if "__" not in name:
            pass
        case _:
            return ()
    take = context.parents[node]
    loop = context.parents[take]
    function = context.parents.get(loop)
    if not (
        isinstance(take, ast.Assign)
        and len(take.targets) == 1
        and isinstance(item := take.targets[0], ast.Name)
        and isinstance(loop, ast.While)
        and isinstance(loop.test, ast.Name)
        and loop.test.id == name
        and loop.body[0] is take
        and len(loop.body) > 1
        and isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef))
        and (index := function.body.index(loop)) > 0
    ):
        return ()
    match function.body[index - 1]:
        case ast.Assign(
            targets=[ast.Name(id=target) as store],
            value=ast.Call(func=ast.Name(id="list") as builder, args=[ast.Name()], keywords=[]),
        ) if target == name and RuntimeNames(context).builtin(builder):
            pass
        case _:
            return ()
    uses = {store, loop.test, receiver}
    if (
        dynamic_namespace(context)
        or any(isinstance(part, (*_EXITS, ast.Yield, ast.YieldFrom)) for part in walk(loop))
        or any(
            part not in uses and (name in binding_names(part) or (isinstance(part, ast.Name) and part.id == name))
            for part in walk(function)
        )
    ):
        return ()
    lines = context.source_lines
    if (
        take.lineno != loop.lineno + 1
        or lines[loop.lineno - 1].strip() != f"while {name}:"
        or lines[take.lineno - 1].strip() != f"{item.id} = {name}.pop(0)"
        or node.end_col_offset is None
    ):
        return ()
    indent = lines[loop.lineno - 1][: loop.col_offset]
    newline = "\r\n" if "\r\n" in context.source else "\n"
    edits = (
        TextEdit(loop.lineno, 1, loop.lineno, 1, f"{indent}{name}.reverse(){newline}"),
        TextEdit(node.lineno, node.col_offset + 1, node.lineno, node.end_col_offset + 1, f"{name}.pop()"),
    )
    return (
        Fix(
            "Reverse the private copy and pop from the end",
            AutofixPolicy.SAFE,
            python_source_hash(context.source),
            edits,
        ),
    )


@final
class _FunctionScan:
    def __init__(
        self,
        function: ast.FunctionDef | ast.AsyncFunctionDef,
        names: RuntimeNames,
        constants: frozenset[str],
        *,
        rebuilds: bool,
    ) -> None:
        self._function = function
        self._names = names
        self._constants = constants
        list_params = _list_parameters(function, names)
        self._params = _stable_parameters(function) if rebuilds or list_params else frozenset[str]()
        self._list_params = list_params & self._params
        self._sequences = _proven_sequences(function, names, self._list_params)
        self._rebound: dict[ast.AST, frozenset[str]] = {}

    def findings(self) -> Iterator[tuple[ast.expr, str]]:
        if not self._sequences and not self._params:
            return
        pending: list[tuple[ast.AST, tuple[ast.AST, ...]]] = [(statement, ()) for statement in self._function.body]
        while pending:
            node, loops = pending.pop()
            if isinstance(node, _NESTED_SCOPES):
                continue
            if loops and (finding := self._lookup(node, loops)) is not None:
                yield finding
            pending.extend(self._scoped_children(node, loops))

    def warnings(
        self,
        *,
        searches: bool,
        sorts: bool,
        set_ops: bool,
        param_membership: bool,
        scalar_aliases: Mapping[str, ModuleScalarAlias],
        small_ints: Mapping[str, ModuleSmallInt],
    ) -> dict[ast.expr, str]:
        warnings: dict[ast.expr, str] = {}
        if searches:
            warnings.update(
                own_item_searches(self._function, self._names, lambda item: _small_iterable(item, self._constants))
            )
        if set_ops:
            eligible = (self._sequences | (self._params - iterator_parameters(self._function, self._names))) - (
                self._constants
            )
            warnings.update(
                rebuilt_set_operations(
                    self._function,
                    self._names,
                    eligible,
                    lambda loop: _small_iteration(loop, self._constants),
                    lambda item: _small_iterable(item, self._constants),
                )
            )
        if param_membership:
            warnings.update(
                sequence_param_lookups(
                    self._function,
                    self._names,
                    self._params,
                    scalar_aliases=scalar_aliases,
                    small_ints=small_ints,
                    is_small_loop=lambda loop: _small_iteration(loop, self._constants),
                    is_small_iterable=lambda item: _small_iterable(item, self._constants),
                )
            )
        if sorts:
            for order in self._sort_orders():
                warnings[order] = (
                    f"`{order.id}.index()` can scan the sequence for each sort key. "
                    "Store each hashable value's first position in a dict before sorting."
                )
        return warnings

    def _sort_orders(self) -> Iterator[ast.Name]:
        for node in _scope_nodes(self._function):
            if not isinstance(node, ast.Call) or not node.keywords:
                continue
            key = next((kw.value for kw in node.keywords if kw.arg == "key"), None)
            if key is None or (order := _index_key(key, self._names)) is None:
                continue
            if self._ranking(order) and self._repeated_sort(node, order):
                yield order

    def _repeated_sort(self, node: ast.Call, order: ast.Name) -> bool:
        match node:
            case ast.Call(func=ast.Name(id="sorted") as function, args=[source]) if self._names.builtin(function):
                return not self._small_sort_input(source)
            case ast.Call(func=ast.Attribute(value=ast.Name() as target, attr="sort"), args=[]):
                return target.id != order.id and self._sortable_list(target)
            case _:
                return False

    def _small_sort_input(self, source: ast.expr) -> bool:
        if isinstance(source, ast.Name):
            source = self._names.assigned_value(source) or source
        return _small_iterable(source, self._constants)

    def _sortable_list(self, target: ast.Name) -> bool:
        if target.id in self._list_params:
            return True
        if target.id not in self._sequences:
            return False
        match self._names.assigned_value(target):
            case ast.List() | ast.ListComp() | ast.Call(func=ast.Name(id="list" | "sorted")):
                return True
            case _:
                return False

    def _ranking(self, order: ast.Name) -> bool:
        match self._names.declarations(order):
            case [ast.arg(annotation=ast.expr() as annotation)]:
                return _sequence_annotation(annotation, self._names)
            case [ast.Name()] if order.id in self._sequences:
                match self._names.assigned_value(order):
                    case ast.Call(args=[ast.Name() as source]):
                        return any(isinstance(item, ast.arg) for item in self._names.declarations(source))
                    case ast.ListComp(generators=[generator]):
                        return not self._small_sort_input(generator.iter)
                    case ast.List() | ast.ListComp() | ast.Tuple():
                        return True
                    case _:
                        return False
            case _:
                return False

    def _scoped_children(
        self, node: ast.AST, loops: tuple[ast.AST, ...]
    ) -> Iterator[tuple[ast.AST, tuple[ast.AST, ...]]]:
        match node:
            case ast.For() | ast.AsyncFor() | ast.While():
                return self._loop_children(node, loops)
            case ast.ListComp() | ast.SetComp() | ast.DictComp() | ast.GeneratorExp():
                return self._comprehension_children(node, loops)
            case ast.Return() | ast.Raise():
                return ((child, ()) for child in children(node))
            case _:
                return ((child, loops) for child in children(node))

    def _loop_children(self, node: _Loop, loops: tuple[ast.AST, ...]) -> Iterator[tuple[ast.AST, tuple[ast.AST, ...]]]:
        inner = loops if _small_iteration(node, self._constants) else (*loops, node)
        if isinstance(node, (ast.For, ast.AsyncFor)):
            yield node.target, loops
            yield node.iter, loops
        else:
            yield node.test, inner
        yield from ((statement, inner) for statement in node.body)
        yield from ((statement, loops) for statement in node.orelse)

    def _comprehension_children(
        self, node: ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp, loops: tuple[ast.AST, ...]
    ) -> Iterator[tuple[ast.AST, tuple[ast.AST, ...]]]:
        first, *rest = node.generators
        small = all(_small_iterable(generator.iter, self._constants) for generator in node.generators)
        inner = loops if small else (*loops, node)
        elements: tuple[ast.expr, ...] = (
            tuple(part for part in (node.key, node.value) if part is not None)
            if isinstance(node, ast.DictComp)
            else (node.elt,)
        )
        yield (first.iter, loops)
        yield from ((generator.iter, inner) for generator in rest)
        yield from ((condition, inner) for generator in node.generators for condition in generator.ifs)
        if isinstance(node, ast.GeneratorExp) and first_answer(self._names.context.parents[node], self._names) is node:
            yield node.elt, loops
            return
        yield from ((element, inner) for element in elements)

    def _lookup(self, node: ast.AST, loops: tuple[ast.AST, ...]) -> tuple[ast.expr, str] | None:
        match node:
            case ast.Compare(ops=ops, comparators=comparators):
                for operator, container in zip(ops, comparators, strict=True):
                    if (
                        isinstance(operator, (ast.In, ast.NotIn))
                        and (message := self._membership_message(container, loops)) is not None
                    ):
                        return node, message
            case ast.Call(func=ast.Attribute(value=receiver, attr=method), args=[_], keywords=[]) if (
                method in _SCAN_METHODS and self._scanned_list_op(receiver, loops)
            ):
                remedy = "a `collections.Counter`" if method == "count" else "a dict index"
                return node, (
                    f"`{ast.unparse(receiver)}.{method}()` scans the whole sequence on every iteration; "
                    f"build {remedy} once before the loop."
                )
            case ast.Call(
                func=ast.Attribute(value=receiver, attr="pop"),
                args=[ast.Constant(value=int() as index)],
                keywords=[],
            ) if not isinstance(index, bool) and index == 0 and self._scanned_list_op(receiver, loops):
                return node, (
                    f"`{ast.unparse(receiver)}.pop(0)` shifts the whole list on every iteration; "
                    "use `collections.deque` and `popleft()` instead."
                )
            case ast.Call(
                func=ast.Attribute(value=receiver, attr="remove"),
                args=[_],
                keywords=[],
            ) if self._scanned_list_op(receiver, loops):
                return node, (
                    f"`{ast.unparse(receiver)}.remove()` scans and shifts the whole list on every iteration; "
                    "filter into a new list or use a set instead."
                )
            case ast.Delete(targets=targets):
                return self._delete_zero_finding(targets, loops)
            case _:
                pass
        return None

    def _membership_message(self, container: ast.expr, loops: tuple[ast.AST, ...]) -> str | None:
        if self._scanned(container, loops):
            return (
                f"`in` scans the sequence `{ast.unparse(container)}` on every iteration; "
                "build a set (or frozenset) once before the loop."
            )
        if self._rebuilt(container, loops):
            return (
                f"`{ast.unparse(container)}` is rebuilt for every membership test; "
                "build a set (or frozenset) once before the loop."
            )
        return None

    def _delete_zero_finding(
        self, targets: Sequence[ast.expr], loops: tuple[ast.AST, ...]
    ) -> tuple[ast.expr, str] | None:
        for target in targets:
            match target:
                case ast.Subscript(value=receiver, slice=ast.Constant(value=int() as index)) if (
                    not isinstance(index, bool) and index == 0 and self._scanned_list_op(receiver, loops)
                ):
                    return target, (
                        f"`del {ast.unparse(receiver)}[0]` shifts the whole list on every iteration; "
                        "use `collections.deque` and `popleft()` instead."
                    )
                case _:
                    pass
        return None

    def _scanned(self, container: ast.expr, loops: tuple[ast.AST, ...]) -> bool:
        return (
            isinstance(container, ast.Name)
            and container.id in self._sequences
            and not any(container.id in self._rebound_in(loop) for loop in loops)
        )

    def _rebuilt(self, container: ast.expr, loops: tuple[ast.AST, ...]) -> bool:
        match container:
            case ast.Call(func=ast.Name(id=builtin) as function, args=[ast.Name(id=name)], keywords=[]):
                return (
                    builtin in _CONTAINER_BUILDERS
                    and self._names.builtin(function)
                    and (name in self._sequences or name in self._params)
                    and _only_copied(name, loops[-1])
                )
            case _:
                return False

    def _scanned_list_op(self, container: ast.expr, loops: tuple[ast.AST, ...]) -> bool:
        return (
            isinstance(container, ast.Name)
            and (container.id in self._sequences or container.id in self._list_params)
            and not any(container.id in self._rebound_in(loop) for loop in loops)
        )

    def _rebound_in(self, loop: ast.AST) -> frozenset[str]:
        if (rebound := self._rebound.get(loop)) is None:
            rebound = self._rebound[loop] = _rebound_names(loop)
        return rebound


@final
class _GroupingScan:
    def __init__(self, names: RuntimeNames) -> None:
        self._names = names

    def findings(self) -> Iterator[Diagnostic]:
        for inner in self._names.context.nodes(ast.ListComp, ast.GeneratorExp):
            match inner.generators:
                case [
                    ast.comprehension(
                        target=ast.Name() as item,
                        iter=ast.Name() as source,
                        ifs=[ast.Compare(left=left, ops=[ast.Eq()], comparators=[right])],
                        is_async=0,
                    )
                ]:
                    pass
                case _:
                    continue
            if not isinstance(inner.elt, ast.Name) or self._names.declarations(inner.elt) != (item,):
                continue
            output = self._eager_grouping_call(inner) if isinstance(inner, ast.GeneratorExp) else inner
            if output is None or (outer := self._outer_grouping(output)) is None:
                continue
            match outer.generators:
                case [
                    ast.comprehension(
                        target=ast.Name() as group,
                        iter=ast.Name() as keys,
                        ifs=[],
                        is_async=0,
                    )
                ]:
                    pass
                case _:
                    continue
            if self._group_keys(left, right, item, group) and self._stable_group_inputs(outer, source, keys):
                yield self._warning(output, source.id)
        for repeated in LoopGroupingScan(self._names).findings():
            yield self._warning(repeated.collected, repeated.rows)

    def _warning(self, collected: ast.expr, rows: str) -> Diagnostic:
        return Diagnostic(
            self._names.context.path,
            collected.lineno,
            collected.col_offset + 1,
            NoQuadraticLookupInLoop.code,
            f"`{rows}` is scanned for every group. For stable, hashable keys, "
            "group the items in a dict once before building the results.",
            severity=Severity.WARNING,
        )

    def _eager_grouping_call(self, generator: ast.GeneratorExp) -> ast.Call | None:
        parent = self._names.context.parents.get(generator)
        match parent:
            case ast.Call(func=builder, args=[argument], keywords=[]) if (
                argument is generator and self._names.imported_qualified(builder) in {"builtins.tuple", "builtins.list"}
            ):
                return parent
            case _:
                return None

    def _outer_grouping(self, output: ast.expr) -> _GroupingOutput | None:
        node: ast.AST = output
        while (parent := self._names.context.parents.get(node)) is not None:
            match parent:
                case ast.DictComp(value=value) | ast.ListComp(elt=value) | ast.SetComp(elt=value):
                    return parent if node is value else None
                case ast.Call() | ast.Dict() | ast.List() | ast.Tuple() | ast.keyword():
                    node = parent
                case _:
                    return None
        return None

    def _group_keys(self, left: ast.expr, right: ast.expr, item: ast.Name, group: ast.Name) -> bool:
        roots: list[tuple[ast.AST, ...]] = []
        for part in (left, right):
            match part:
                case (ast.Name() as root) | ast.Attribute(value=ast.Name() as root):
                    roots.append(self._names.declarations(root))
                case _:
                    return False
        return roots in ([(item,), (group,)], [(group,), (item,)])

    def _stable_group_inputs(self, outer: _GroupingOutput, source: ast.Name, keys: ast.Name) -> bool:
        source_binding = self._group_sequence(source)
        key_binding = self._group_sequence(keys)
        if source_binding is None or key_binding is None or source_binding is key_binding:
            return False
        return not any(
            isinstance(use, ast.Name)
            and isinstance(use.ctx, ast.Load)
            and use not in {source, keys}
            and self._group_sequence(use) in {source_binding, key_binding}
            for use in walk(outer)
        )

    def _group_sequence(self, value: ast.Name) -> ast.AST | None:
        seen: set[ast.AST] = set()
        while len(declarations := self._names.declarations(value)) == 1:
            binding = declarations[0]
            if binding in seen:
                return None
            seen.add(binding)
            source = self._names.assigned_value(value)
            if isinstance(source, ast.Name):
                value = source
                continue
            if isinstance(binding, ast.arg) and binding.annotation is not None:
                return binding if _sequence_annotation(binding.annotation, self._names) else None
            if isinstance(source, ast.Await):
                parent = self._names.context.parents.get(binding)
                if isinstance(parent, ast.AnnAssign) and _sequence_annotation(parent.annotation, self._names):
                    return binding
            return None
        return None


def _sequence_annotation(annotation: ast.expr, names: RuntimeNames) -> bool:
    base = annotation.value if isinstance(annotation, ast.Subscript) else annotation
    kind = names.imported_qualified(base)
    match annotation:
        case ast.Subscript(slice=ast.Tuple(elts=[_, ast.Constant(value=value)])) if value is Ellipsis:
            return kind in {"builtins.tuple", "typing.Tuple"}
        case _:
            return kind in {"builtins.list", "typing.List", "typing.Sequence", "collections.abc.Sequence"}


def _index_key(key: ast.expr, names: RuntimeNames) -> ast.Name | None:
    match key:
        case ast.Attribute(value=ast.Name() as order, attr="index"):
            return order
        case ast.Lambda(args=ast.arguments(args=[item], posonlyargs=[], kwonlyargs=[], vararg=None, kwarg=None)):
            body = key.body
        case _:
            return None
    match body:
        case ast.IfExp():
            parts = [body.body, body.orelse]
        case ast.Tuple():
            parts = body.elts
        case _:
            parts = [body]
    for part in parts:
        match part:
            case ast.Call(func=ast.Attribute(value=ast.Name() as order, attr="index"), args=[arg], keywords=[]) if (
                order.id != item.arg and _search_root(arg, names) == item.arg
            ):
                return order
            case _:
                pass
    return None


def _search_root(arg: ast.expr, names: RuntimeNames) -> str | None:
    match arg:
        case ast.Call(func=ast.Name(id="str") as function, args=[value], keywords=[]) if names.builtin(function):
            return expression_root(value)
        case _:
            return expression_root(arg)


def _proven_sequences(
    function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames, list_params: frozenset[str]
) -> frozenset[str]:
    parameters = function.args
    proven: set[str] = set()
    grown: set[str] = set()
    empty: set[str] = set()
    disproven = {
        argument.arg
        for argument in (
            *parameters.posonlyargs,
            *parameters.args,
            *parameters.kwonlyargs,
            parameters.vararg,
            parameters.kwarg,
        )
        if argument is not None
    }
    for node in _scope_nodes(function):
        match node:
            case (
                ast.Assign(targets=[ast.Name(id=name) as target], value=value)
                | ast.AnnAssign(target=ast.Name(id=name) as target, value=ast.expr() as value)
            ):
                unbounded = _unbounded_sequence(value, names) or _copies_list(target, value, list_params, names)
                literal_list = isinstance(value, ast.List) and not unbounded
                (proven if unbounded or literal_list else disproven).add(name)
                if literal_list:
                    empty.add(name)
            case ast.AugAssign(target=ast.Name(id=name), op=ast.Add()):
                grown.add(name)
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method)) if method in _GROWTH_METHODS:
                grown.add(name)
            case ast.Global(names=declared) | ast.Nonlocal(names=declared):
                disproven.update(declared)
            case _:
                disproven.update(_other_bindings(node))
    return frozenset(proven - disproven - (empty - grown))


def _list_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef, names: RuntimeNames) -> frozenset[str]:
    parameters = function.args
    return frozenset(
        argument.arg
        for argument in (*parameters.posonlyargs, *parameters.args, *parameters.kwonlyargs)
        if argument.annotation is not None and _is_list_annotation(argument.annotation, names)
    )


def _stable_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    parameters = function.args
    candidates = {argument.arg for argument in (*parameters.posonlyargs, *parameters.args, *parameters.kwonlyargs)}
    if not candidates:
        return frozenset()
    rebound: set[str] = set()
    for node in _scope_nodes(function):
        match node:
            case ast.Assign(targets=targets):
                for target in targets:
                    rebound.update(target_names(target))
            case ast.AnnAssign(target=target):
                rebound.update(target_names(target))
            case ast.Global(names=declared) | ast.Nonlocal(names=declared):
                rebound.update(declared)
            case _:
                rebound.update(_other_bindings(node))
    return frozenset(candidates - rebound)


def _is_list_annotation(annotation: ast.expr, names: RuntimeNames) -> bool:
    match annotation:
        case ast.Name(id="list") as target:
            return names.builtin(target)
        case ast.Subscript(value=ast.Name(id="list") as target):
            return names.builtin(target)
        case _:
            return False


def _scope_nodes(function: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, _NESTED_SCOPES):
            pending.extend(children(node))


def _other_bindings(node: ast.AST) -> Iterator[str]:
    match node:
        case ast.Assign(targets=targets):
            for target in targets:
                if not isinstance(target, ast.Name):
                    yield from target_names(target)
                elif len(targets) > 1:
                    yield target.id
        case ast.AugAssign(target=ast.Name(id=name)) | ast.NamedExpr(target=ast.Name(id=name)):
            yield name
        case ast.For(target=target) | ast.AsyncFor(target=target) | ast.comprehension(target=target):
            yield from target_names(target)
        case ast.With(items=items) | ast.AsyncWith(items=items):
            for item in items:
                if item.optional_vars is not None:
                    yield from target_names(item.optional_vars)
        case (
            ast.ExceptHandler(name=str() as name)
            | ast.MatchAs(name=str() as name)
            | ast.MatchStar(name=str() as name)
            | ast.MatchMapping(rest=str() as name)
        ):
            yield name
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            yield name
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            for alias in aliases:
                yield alias.asname or alias.name.split(".")[0]
        case ast.Delete(targets=targets):
            for target in targets:
                if isinstance(target, ast.Name):
                    yield target.id
        case _:
            pass


def _copies_list(target: ast.Name, value: ast.expr, list_params: frozenset[str], names: RuntimeNames) -> bool:
    if not list_params or "__" in target.id:
        return False
    match value:
        case (
            ast.Call(func=ast.Attribute(value=ast.Name() as source, attr="copy"), args=[], keywords=[])
            | ast.Subscript(value=ast.Name() as source, slice=ast.Slice(lower=None, upper=None, step=None))
        ):
            return (
                source.id in list_params
                and "__" not in source.id
                and len(names.declarations(source)) == 1
                and names.declarations(target) == (target,)
            )
        case _:
            return False


def _unbounded_sequence(value: ast.expr, names: RuntimeNames) -> bool:
    match value:
        case ast.ListComp():
            return True
        case ast.List(elts=elements) | ast.Tuple(elts=elements):
            return any(isinstance(element, ast.Starred) for element in elements)
        case ast.Call(func=ast.Name(id=builtin) as function, args=[argument], keywords=keywords):
            return (
                builtin in _SEQUENCE_BUILDERS
                and names.builtin(function)
                and not isinstance(argument, ast.Constant)
                and not _small_iterable(argument, frozenset())
                and (builtin == "sorted" or not keywords)
            )
        case _:
            return False


def _small_module_constants(tree: ast.Module) -> frozenset[str]:
    bindings: dict[str, list[bool]] = {}
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ):
                bindings.setdefault(name, []).append(_small_display(value))
            case _:
                for name in _other_bindings(statement):
                    bindings.setdefault(name, []).append(False)
    return frozenset(name for name, proofs in bindings.items() if proofs == [True])


def _small_display(value: ast.expr) -> bool:
    match value:
        case ast.List(elts=elements) | ast.Tuple(elts=elements) | ast.Set(elts=elements):
            return len(elements) <= _SMALL_ITERATION and not any(
                isinstance(element, ast.Starred) for element in elements
            )
        case _:
            return False


def _small_iterable(iterable: ast.expr, constants: frozenset[str]) -> bool:
    match iterable:
        case ast.List() | ast.Tuple() | ast.Set():
            return _small_display(iterable)
        case ast.Name(id=name):
            return name in constants
        case ast.Call(func=ast.Name(id="range"), args=bounds, keywords=[]):
            return _small_range(bounds)
        case _:
            return False


def _small_range(bounds: Sequence[ast.expr]) -> bool:
    values: list[int] = []
    for bound in bounds:
        match bound:
            case ast.Constant(value=int() as value):
                values.append(value)
            case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() as value)):
                values.append(-value)
            case _:
                return False
    try:
        return not range(*values)[_SMALL_ITERATION:]
    except TypeError, ValueError:
        return False


def _small_iteration(loop: _Loop, constants: frozenset[str]) -> bool:
    if isinstance(loop, (ast.For, ast.AsyncFor)) and _small_iterable(loop.iter, constants):
        return True
    return (
        bool(loop.body)
        and isinstance(loop.body[-1], _EXITS)
        and not any(isinstance(node, ast.Continue) for statement in loop.body[:-1] for node in walk(statement))
    )


def _only_copied(name: str, loop: ast.AST) -> bool:
    uses = 0
    copies = 0
    for node in walk(loop):
        match node:
            case ast.Name(id=used) if used == name:
                uses += 1
            case ast.Call(func=ast.Name(id=builtin), args=[ast.Name(id=used)], keywords=[]) if (
                used == name and builtin in _CONTAINER_BUILDERS
            ):
                copies += 1
            case _:
                pass
    return uses == copies


def _rebound_names(loop: ast.AST) -> frozenset[str]:
    body = loop.body if isinstance(loop, (ast.For, ast.AsyncFor, ast.While)) else ()
    return frozenset(
        target
        for statement in body
        for node in walk(statement)
        if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr))
        for target in _assigned(node)
    )


def _assigned(node: ast.Assign | ast.AnnAssign | ast.NamedExpr) -> Iterator[str]:
    targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
    for target in targets:
        yield from target_names(target)
