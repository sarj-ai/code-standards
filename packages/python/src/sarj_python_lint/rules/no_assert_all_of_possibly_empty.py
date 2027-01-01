import ast
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
import sys
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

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
from sarj_python_lint.rules._api_contract import call_argument
from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts, root_name
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._namespace_access import dynamic_namespace_access
from sarj_python_lint.rules._one_line import on_one_line


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef

_PATH: Final = "tests/test_orders.py"
_HEAD: Final = """\
from app.orders import cancel_all


def test_cancel_all_cancels_every_order(orders) -> None:
    cancelled = cancel_all(orders)
"""
_EVERY: Final = _HEAD + '    assert all(order.status == "cancelled" for order in cancelled)\n'
_VALUES: Final = _HEAD + '    assert {order.status for order in cancelled} == {"cancelled"}\n'
_LOOP: Final = _HEAD + '    for order in cancelled:\n        assert order.status == "cancelled"\n'
_COUNTED: Final = (
    _HEAD + '    assert len(cancelled) == 2\n    assert all(order.status == "cancelled" for order in cancelled)\n'
)
_SAME_ELEMENTS: Final = frozenset(
    {"dict", "enumerate", "frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"}
)
_ONE_SHOT_BUILTINS: Final = frozenset({"enumerate", "iter", "map", "reversed", "zip"})
_SHRINKING_METHODS: Final = frozenset({"clear", "difference_update", "discard", "intersection_update", "pop", "remove"})
_GROWING_METHODS: Final = frozenset({"add", "append", "extend", "insert", "update"})
_CONTAINER_TYPES: Final = frozenset({"bytearray", "deque", "dict", "list", "set"})
_PATCH_CALL_NAMES: Final = frozenset({"patch", "setattr", "delattr", "setitem"})
_PATCH_METHOD_ATTRS: Final = frozenset({"setattr", "delattr", "setitem", "__setattr__", "__delattr__"})
_MODULE_PATCH_ATTRS: Final = _PATCH_METHOD_ATTRS | {"patch", "MonkeyPatch"}
_PATCH_IMPORT_SYMBOLS: Final[Mapping[str, frozenset[str]]] = {
    "unittest": frozenset({"mock"}),
    "builtins": frozenset({"setattr", "delattr"}),
    "operator": frozenset({"setitem", "delitem"}),
    "pytest": frozenset({"MonkeyPatch"}),
    "_pytest.monkeypatch": frozenset({"MonkeyPatch"}),
}
_PATCH_SUBATTRS: Final = frozenset({"dict", "multiple", "object"})
_MOCK_OWNER_NAMES: Final = frozenset({"mock", "mocker", "monkeypatch"})
_PATCH_ARG_NAMES: Final = _MOCK_OWNER_NAMES | {"patch"}
_EQUALITY_ASSERTS: Final = frozenset({"assertCountEqual", "assertEqual", "assertListEqual"})
_POSITIVE_ASSERTS: Final = _EQUALITY_ASSERTS | {
    "assertDictEqual",
    "assertIn",
    "assertIs",
    "assertMultiLineEqual",
    "assertRegex",
    "assertSetEqual",
    "assertTupleEqual",
}
_TELLING_ASSERTS: Final = _POSITIVE_ASSERTS | {"assertGreater", "assertGreaterEqual"}
_PARAMETERIZED: Final = frozenset({"parameterized", "parameterized.parameterized"})
_VIEWS: Final = frozenset({"copy", "items", "keys", "values"})
_EXECUTOR_CLASSES: Final = frozenset(
    {
        "concurrent.futures.ThreadPoolExecutor",
        "concurrent.futures.ProcessPoolExecutor",
    }
)
_EXECUTOR_MAP_KEYWORDS: Final = frozenset({"timeout", "chunksize", "buffersize"})
_BUILTIN_MAP_KEYWORDS: Final = frozenset({"strict"})


class _Claim(NamedTuple):
    function: _Function
    check: ast.Assert
    generator: ast.GeneratorExp
    operator: ast.cmpop
    value: ast.expr
    expected: ast.expr | None


class _LoopClaim(NamedTuple):
    loop: ast.For
    changed: frozenset[str]


class _Pos(NamedTuple):
    line: int
    col: int


class _ReadMark(NamedTuple):
    key: str
    pos: _Pos


class _ShrinkEvent(NamedTuple):
    start: _Pos
    end: _Pos


@dataclass(frozen=True, slots=True)
class _GroupingTargets:
    init: ast.Name
    loop: ast.Name


_UNBOUNDED_POS: Final = _Pos(sys.maxsize, sys.maxsize)
_UNBOUNDED_EVENT: Final = _ShrinkEvent(_UNBOUNDED_POS, _UNBOUNDED_POS)


@final
class NoAssertAllOfPossiblyEmpty(Rule):
    id = "no-assert-all-of-possibly-empty"
    code = "SARJ817"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Compare the set of values in a test instead of asserting `all(...)`, or in a loop, on what may be empty.",
        rationale=(
            '`assert all(order.status == "cancelled" for order in cancelled)` passes when `cancelled` is empty, so '
            "the test stays green when the code under test returns nothing. "
            '`assert {order.status for order in cancelled} == {"cancelled"}` is as short, fails for an empty result '
            "and shows the wrong values when it fails. A loop has the same hole: "
            '`for order in cancelled: assert order.status == "cancelled"` checks nothing then.'
        ),
        remediation=(
            "Compare the set of values with the one expected value, or write `<=` instead of `==` when an empty "
            "result is right too. For identity checks, keep the predicate and compare its results with `{True}`, "
            "as in `assert {row.active is False for row in rows} == {True}`. When the values are not hashable, "
            "compare the whole list. If a filter can legitimately match nothing in some `parameterized.expand` "
            "cases, include the expected matches in each row and assert them explicitly. When a loop says more than "
            "one comparison can, assert the number of elements before it, as in `assert len(cancelled) == 2`."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Reports `assert all(value == expected for item in items)`, also with `is`, in a test function of "
                "a `test_*.py` module when exactly one side reads the loop variable. Also reports conditions that say "
                "what each item is: `item.passed`, `item.path.exists()`, `item[0]` and `'ok' in item.text`. Conditions "
                "that only rule something out (`!=`, `not`, `not in`) or give a bound, `isinstance` and several `for` "
                "clauses are not reported."
            ),
            (
                "Also reports the outermost `for` statement of such a test when an `assert` or a unittest equality, "
                "`assertIn`, `assertIs`, `assertRegex` or `assertTrue` in it says what an element, or a value computed "
                "from it, is. A comparison with `None`, `False`, zero or an empty value is right for an empty list too. "
                "`async for`, `while`, `range(...)` and loops in helpers are not reported. Besides the evidence below, "
                "an assertion about a name that the loop changes counts, and so does an `append` in a `with` block."
            ),
            (
                "Stays silent when the function shows that `items` has elements: an assertion that reads it or "
                "a name computed from it, `items[0]` with a literal index, an unpacking, `min`, `max` or `next`, "
                "an unconditional `items.append(...)` preceding the check (outside `if`/`match`/`try`/`with` blocks, "
                "nested scopes, rebound/multi-target or shrunk targets, or loops that may run zero times or skip via "
                "`break`/`continue`), a non-empty literal, a sum with one, a comprehension over one, the `model_fields` of a class, sequence repetition by a positive "
                "integer literal (`items * n` or `n * items`, excluding booleans), an unshadowed `range(...)` with "
                "literal or single-assigned integer bounds that yield at least one value (or an imported/unbound "
                "UPPER_CASE count in `range(COUNT)` or `range(0, COUNT)`), an unshadowed `map(...)` or `.map(...)` on "
                "a single-bound unmutated `concurrent.futures.ThreadPoolExecutor` or `ProcessPoolExecutor` imported "
                "directly at module level whose every iterable argument is proven non-empty (without starred arguments, "
                "unknown keyword arguments, or runtime mock `patch`/`setattr` calls in the test), an UPPER_CASE or "
                "CapWords name, or an `if` that reads it. So does an expression made of constants and classes only, `product(...)` of such "
                "lists, `zip(..., strict=True)` with one of them, and a function or fixture of the module whose name is "
                "unique there and that returns or yields such a list each time. Unmaterialized one-shot iterators (`map`, executor "
                "`pool.map`, `zip`, `iter`, `enumerate`, `reversed`, generator expressions) only count on their first "
                "unrepeated read. Executors created via helpers, aliased, passed to calls, or mutated are not "
                "recognised. What that other assertion proves is not judged, except that `is not None`, `isinstance`, "
                "`not in`, `not items` and another `all(...)` prove nothing. The result of a call that gets `items` "
                "counts as computed from it. With an `if` clause nothing counts as proof, because the filter can drop "
                "every element."
            ),
            (
                "An exact positive integer `call_count` counts for consecutive unfiltered `call_args_list` "
                "checks on the same mock or direct child. The count must immediately follow passing a fresh "
                "`unittest.mock.Mock` or `MagicMock` as the only argument to a function, or leaving a plain "
                "`patch` block with a literal or f-string target. Inside the block, calls must use bare names "
                "without arguments. Imports, attribute access and references to the captured mock rule it out. "
                "The checks must compare indexed arguments to constants. Tests with nested functions or lambdas "
                "cannot use this evidence. Called code, including helpers, and argument comparisons are assumed "
                "to preserve the mock's recording machinery."
            ),
            (
                "For `parameterized.expand` imported at module level with an inline list or tuple passed positionally or as "
                "`input=`, a filtered `all(...)` still gets a warning. With at least two explicit rows, the rule "
                "replaces a proposed set comparison with advice to check each case's expected matches, because "
                "some cases may have none. Starred rows do not count. Ambiguous or mutated imports keep the usual advice."
            ),
            (
                "A direct lookup `groups[key]` can prove an unfiltered `assert all(...)` checks at least one element. "
                "The test must call the builtin `all` and assign `groups` once from a module-level helper. "
                "The helper starts with a fresh empty dict, "
                "fills it in one loop with `buckets.setdefault(key, []).append(value)` and returns it directly. "
                "Every present key then has an element, and an absent key raises `KeyError`. The test may index, "
                "iterate or unpack the buckets. Mutating them, aliasing them or passing them to calls prevents this proof."
            ),
            (
                "The rule keeps the warning inside `try` or `with`, on decorated tests or helpers, and when a class "
                "has bases or decorators. It also checks for rebinding, explicitly mangled names, references "
                "to the test, `pytestmark`, dynamic xfail markers, runtime patching and dynamic namespace access in "
                "the module. It cannot see patches from other files such as autouse fixtures in `conftest.py`."
            ),
            (
                "Other elements that a fixture or helper always provides, or one from another file, are not recognised. The set comparison "
                "is still the stronger check there. The rule skips helpers, nested functions, fixtures and tests or "
                "classes with a `parametrize` or `given` decorator because an empty result can be right for some of the "
                "inputs. An alias of such a decorator is not recognised."
            ),
            (
                "The edit is a suggestion: the values may not be hashable, and a test that was empty all along fails "
                "after it. It is withheld for a property or a call, which may answer with another true value than `True`, "
                "next to comments, for an expected value that is not a constant, name, "
                "attribute, `str(...)` or tuple of these, for `is` with anything but a constant or an UPPER_CASE member, for "
                "values that are visibly lists, dictionaries or sets, and for conditional expressions, lambdas and "
                "walruses. An identity check must also parse unchanged in the suggestion. The set comprehension "
                "checks every element even after a mismatch."
            ),
        ),
        examples={
            "possibly-empty": RuleExample(
                title="An empty result passes",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _EVERY},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "empty-loop": RuleExample(
                title="A loop over an empty result checks nothing",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _LOOP},
                focus_path=_PATH,
                expected_count=1,
                public=False,
            ),
            "set-of-values": RuleExample(
                title="The set of values is compared",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _VALUES},
                focus_path=_PATH,
                expected_count=0,
                public=True,
            ),
            "counted-first": RuleExample(
                title="The number of elements is asserted",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _COUNTED},
                focus_path=_PATH,
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or ("all" not in context.symbol_source and "for" not in context.symbol_source)
            or not context.path.stem.startswith("test_")
        ):
            return []
        loops = [self._loop_diagnostic(context, loop) for loop in _unproven_loops(context, context.tree)]
        found = list(_unproven_claims(context, context.tree))
        if not found:
            return loops
        comments = comment_line_numbers(context.source)
        return [*(self._diagnostic(context, claim, comments) for claim in found), *loops]

    def _loop_diagnostic(self, context: PythonFileContext, loop: ast.For) -> Diagnostic:
        return Diagnostic(
            path=context.path,
            line=loop.lineno,
            col=loop.col_offset + 1,
            code=self.code,
            message=(
                f"this loop checks nothing when `{ast.unparse(loop.iter)}` is empty, so the test passes then; "
                "assert the elements or their number"
            ),
            severity=Severity.WARNING,
        )

    def _diagnostic(self, context: PythonFileContext, claim: _Claim, comments: frozenset[int]) -> Diagnostic:
        test = claim.check.test
        end = test.end_lineno or test.lineno
        [clause] = claim.generator.generators
        replacement = _replacement(claim, context.source)
        if replacement is not None and clause.ifs and _expands_multiple_cases(context, claim.function):
            replacement = None
            advice = "assert the expected matches for each case, including cases that expect none"
        else:
            advice = "assert the elements or their number" if replacement is None else f"write `assert {replacement}`"
        items = ast.unparse(clause.iter)
        return Diagnostic(
            path=context.path,
            line=claim.check.lineno,
            col=claim.check.col_offset + 1,
            code=self.code,
            message=f"`all(...)` also passes when nothing in `{items}` is checked; {advice}",
            severity=Severity.WARNING,
            fixes=(
                ()
                if replacement is None or not comments.isdisjoint(range(test.lineno, end + 1))
                else (
                    Fix(
                        "Compare the set of values",
                        AutofixPolicy.SUGGESTION,
                        python_source_hash(context.source),
                        (TextEdit(test.lineno, test.col_offset + 1, end, (test.end_col_offset or 0) + 1, replacement),),
                    ),
                )
            ),
        )


def _expands_multiple_cases(context: PythonFileContext, function: _Function) -> bool:
    for decorator in function.decorator_list:
        match decorator:
            case ast.Call(func=ast.Attribute(value=owner, attr="expand")) if _is_parameterized(
                context, function, owner
            ):
                table = call_argument(decorator, 0, "input")
                if (
                    isinstance(table, ast.List | ast.Tuple)
                    and sum(not isinstance(row, ast.Starred) for row in table.elts) > 1
                ):
                    return True
            case _:
                pass
    return False


def _is_parameterized(context: PythonFileContext, function: _Function, owner: ast.expr) -> bool:
    return context.module_imports.resolves(owner, sources=_PARAMETERIZED, symbol="parameterized") and _direct_import(
        context, context.parents[function], owner
    )


def _direct_import(context: PythonFileContext, scope: ast.AST, owner: ast.expr) -> bool:
    name = root_name(owner)
    inventory = context.binding_inventory
    local_bindings = inventory.bindings.get(scope, {}) if scope is not context.tree else ()
    if (
        inventory.wildcard
        or name is None
        or name in inventory.mutated
        or name in inventory.external_bindings
        or name in local_bindings
    ):
        return False
    match inventory.bindings.get(context.tree, {}).get(name):
        case [ast.alias() as binding]:
            return context.parents[context.parents[binding]] is context.tree
        case _:
            return False


def _unproven_claims(context: PythonFileContext, tree: ast.Module) -> Iterator[_Claim]:
    for function in _test_functions(tree):
        claims = () if _runs_for_many_inputs(function) else tuple(_claims(function))
        if claims:
            evidence = _Evidence(context, function, skipped=None, helpers=frozenset())
            counted = _counted_histories(context, function, claims)
            for claim in claims:
                if claim.check not in counted and not evidence.proves_elements(claim):
                    yield claim


def _unproven_loops(context: PythonFileContext, tree: ast.Module) -> Iterator[ast.For]:
    for function in _test_functions(tree):
        if _runs_for_many_inputs(function):
            continue
        for claim in _outermost_loop_claims(function):
            if not _Evidence(context, function, skipped=claim.loop, helpers=frozenset()).proves_iterations(claim):
                yield claim.loop


def _outermost_loop_claims(node: ast.AST) -> Iterator[_LoopClaim]:
    for child in children(node):
        match child:
            case (
                ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.ClassDef()
                | ast.Lambda()
                | ast.AsyncFor()
                | ast.While()
                | ast.For(iter=ast.Call(func=ast.Name(id="range")))
            ):
                continue
            case ast.For(target=target, body=body):
                nodes = tuple(_own_nodes(ast.Module(body=body, type_ignores=[])))
                element = _names_from_element(target, nodes)
                if any(_says_what_element_is(item, element) for item in nodes):
                    yield _LoopClaim(child, frozenset(_names_changed_by(nodes)))
            case _:
                yield from _outermost_loop_claims(child)


def _names_from_element(target: ast.expr, nodes: Sequence[ast.AST]) -> frozenset[str]:
    names = _names(target)
    for node in nodes:
        match node:
            case ast.Assign(value=value, targets=targets) if not names.isdisjoint(_names(value)):
                names = names.union(*(_names(bound) for bound in targets))
            case (
                ast.AnnAssign(target=bound, value=ast.expr() as value)
                | ast.NamedExpr(target=bound, value=value)
                | ast.For(target=bound, iter=value)
                | ast.AsyncFor(target=bound, iter=value)
                | ast.withitem(optional_vars=ast.expr() as bound, context_expr=value)
            ) if not names.isdisjoint(_names(value)):
                names |= _names(bound)
            case _:
                pass
    return names


def _names_changed_by(nodes: Sequence[ast.AST]) -> Iterator[str]:
    for node in nodes:
        match node:
            case ast.Name(id=name, ctx=ast.Store()):
                yield name
            case (
                ast.Subscript(value=owner, ctx=ast.Store())
                | ast.Call(func=ast.Attribute(value=owner, attr="add" | "append" | "extend" | "insert" | "update"))
            ) if (name := root_name(owner)) is not None:
                yield name
            case _:
                pass


def _says_what_element_is(node: ast.AST, element: frozenset[str]) -> bool:
    match node:
        case (
            ast.Assert(test=condition)
            | ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr="assertTrue"), args=[condition, *_])
        ):
            return not element.isdisjoint(_names(condition)) and _holds_only_for_elements(condition)
        case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=name), args=[left, right, *_]) if (
            name in _POSITIVE_ASSERTS
        ):
            return not element.isdisjoint(_names(left) | _names(right)) and not (_is_absent(left) or _is_absent(right))
        case _:
            return False


def _holds_only_for_elements(condition: ast.expr) -> bool:
    match condition:
        case ast.BoolOp(op=ast.And(), values=values):
            return any(_holds_only_for_elements(value) for value in values)
        case ast.BoolOp(values=values):
            return all(_holds_only_for_elements(value) for value in values)
        case ast.Compare(left=left, ops=[ast.Eq() | ast.Is() | ast.In()], comparators=[right]):
            return not (_is_absent(left) or _is_absent(right))
        case ast.Attribute() | ast.Call() | ast.Name() | ast.Subscript():
            return not _is_type_check(condition)
        case _:
            return False


def _is_absent(value: ast.expr) -> bool:
    match value:
        case ast.Constant(value=constant):
            return not constant
        case ast.List(elts=[]) | ast.Tuple(elts=[]) | ast.Dict(keys=[]) | ast.Call(func=ast.Name(id="set"), args=[]):
            return True
        case _:
            return False


def _counted_histories(context: PythonFileContext, function: _Function, claims: tuple[_Claim, ...]) -> set[ast.stmt]:
    histories = {claim.check: owner for claim in claims if (owner := _history_owner(claim))}
    counted: set[ast.stmt] = set()
    if histories and not any(
        node is not function and isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda)
        for node in walk_ast(function)
    ):
        active = None
        for index, statement in enumerate(function.body):
            if active and isinstance(statement, ast.Assert) and histories.get(statement) == active:
                counted.add(statement)
            else:
                active = _counted_mock(context, function, index)
    return counted


def _history_owner(claim: _Claim) -> tuple[str, ...] | None:
    [clause] = claim.generator.generators
    if clause.ifs or clause.is_async or not isinstance(claim.expected, ast.Constant):
        return None
    match clause:
        case ast.comprehension(target=ast.Name(id=item), iter=ast.Attribute(value=owner, attr="call_args_list")):
            value = claim.value
            while isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Constant):
                value = value.value
            if (
                value is not claim.value
                and isinstance(value, ast.Attribute)
                and value.attr in {"args", "kwargs"}
                and isinstance(value.value, ast.Name)
                and value.value.id == item
            ):
                return dotted_parts(owner)
        case _:
            pass
    return None


def _counted_mock(context: PythonFileContext, function: _Function, index: int) -> tuple[str, ...] | None:
    match function.body[index]:
        case ast.Assert(
            test=ast.Compare(
                left=ast.Attribute(value=owner, attr="call_count"), ops=[ast.Eq()], comparators=[ast.Constant(value=n)]
            )
        ) if type(n) is int and n > 0:
            match dotted_parts(owner):
                case (name,) | (name, _) as parts if _fresh_mock(context, function, index, name):
                    return parts
                case _:
                    pass
        case _:
            pass
    return None


def _fresh_mock(context: PythonFileContext, function: _Function, index: int, name: str) -> bool:
    bindings = context.binding_inventory.bindings.get(function, {})
    if len(bindings.get(name, ())) != 1 or "all" in bindings or not context.module_imports.builtin_is_unshadowed("all"):
        return False
    match function.body[:index]:
        case [
            *_,
            ast.Assign(targets=[ast.Name(id=target)], value=ast.Call(func=factory, args=[], keywords=options)),
            ast.Expr(value=ast.Call(func=ast.Name(), args=[ast.Name(id=arg)], keywords=[])),
        ] if target == arg == name and all(option.arg == "spec_set" for option in options):
            sources = {"unittest.mock.Mock", "unittest.mock.MagicMock"}
        case [
            *_,
            ast.With(
                items=[
                    ast.withitem(
                        context_expr=ast.Call(
                            func=factory, args=[ast.Constant(value=str()) | ast.JoinedStr()], keywords=[]
                        ),
                        optional_vars=ast.Name(id=target),
                    )
                ],
                body=body,
            ),
        ] if target == name and _plain_patch_body(body, name):
            sources = {"unittest.mock.patch"}
        case _:
            return False
    return context.module_imports.resolved_qualified_name(factory) in sources and _direct_import(
        context, function, factory
    )


def _plain_patch_body(body: Sequence[ast.stmt], name: str) -> bool:
    for statement in body:
        for node in walk_ast(statement):
            match node:
                case ast.Call(func=ast.Name(), args=[], keywords=[]):
                    continue
                case ast.Call() | ast.Attribute() | ast.Import() | ast.ImportFrom():
                    return False
                case ast.Name(id=read) if read == name:
                    return False
                case _:
                    pass
    return True


def _test_functions(node: ast.AST) -> Iterator[_Function]:
    for child in children(node):
        match child:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) if name.startswith("test"):
                yield child
            case ast.ClassDef() if not _runs_for_many_inputs(child):
                yield from _test_functions(child)
            case _:
                pass


def _claims(function: _Function) -> Iterator[_Claim]:
    for node in _own_nodes(function):
        match node:
            case ast.Assert(
                test=ast.Call(
                    func=ast.Name(id="all"),
                    args=[
                        ast.GeneratorExp(
                            elt=ast.Compare(left=left, ops=[ast.Eq() | ast.Is() as operator], comparators=[right]),
                            generators=[clause],
                        ) as generator
                    ],
                    keywords=[],
                )
            ):
                items = _names(clause.target)
                varies = (not items.isdisjoint(_names(left)), not items.isdisjoint(_names(right)))
                if varies == (True, False):
                    yield _Claim(function, node, generator, operator, left, right)
                elif varies == (False, True):
                    yield _Claim(function, node, generator, operator, right, left)
            case ast.Assert(
                test=ast.Call(
                    func=ast.Name(id="all"),
                    args=[
                        ast.GeneratorExp(
                            elt=ast.Attribute() | ast.Call() | ast.Subscript() | ast.Compare(ops=[ast.In()]) as holds,
                            generators=[clause],
                        ) as generator
                    ],
                    keywords=[],
                )
            ) if not (_is_type_check(holds) or _names(clause.target).isdisjoint(_names(holds))):
                expected = ast.Constant(value=True) if isinstance(holds, ast.Compare) else None
                yield _Claim(function, node, generator, ast.Is(), holds, expected)
            case _:
                pass


def _is_type_check(expression: ast.expr) -> bool:
    match expression:
        case ast.Call(func=ast.Name(id="isinstance")):
            return True
        case _:
            return False


def _names(expression: ast.expr) -> frozenset[str]:
    return frozenset(node.id for node in walk_ast(expression) if isinstance(node, ast.Name))


@final
class _Evidence:
    def __init__(
        self,
        context: PythonFileContext,
        function: _Function,
        *,
        skipped: ast.For | None,
        helpers: frozenset[str],
    ) -> None:
        self._helpers = helpers
        self._skipped = skipped
        self._context = context
        self._function = function
        self._function_bindings = context.binding_inventory.bindings.get(function, {})
        self._values: defaultdict[str, list[ast.expr]] = defaultdict(list)
        self._multi_target_names: set[str] = set()
        for node in _own_nodes(function):
            match node:
                case ast.Assign(targets=targets, value=value):
                    if len(targets) > 1:
                        for target in targets:
                            if isinstance(target, ast.Name):
                                self._multi_target_names.add(target.id)
                                self._values[target.id].append(value)
                    elif len(targets) == 1 and isinstance(targets[0], ast.Name):
                        self._values[targets[0].id].append(value)
                case (
                    ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                    | ast.NamedExpr(target=ast.Name(id=name), value=value)
                ):
                    self._values[name].append(value)
                case _:
                    pass

        self._shrink_events = _shrink_events(context, function, self._values)
        self._growth_positions = _growth_positions(function, self._values)
        self._has_runtime_patch = _has_runtime_patch(context, function)
        raw_reads: defaultdict[str, list[_Pos]] = defaultdict(list)
        for mark in _read_expressions(function, skipped):
            raw_reads[mark.key].append(mark.pos)
        self._read_positions = self._with_sources(raw_reads)
        self._read = frozenset(self._read_positions)
        self._appended_at: dict[str, _Pos] = {}
        self._collect_top_level_appends(function.body)

    def _with_sources(self, read: defaultdict[str, list[_Pos]]) -> dict[str, tuple[_Pos, ...]]:
        unread = {ast.dump(ast.Name(name, ast.Load())): values for name, values in self._values.items()}
        while computed := read.keys() & unread.keys():
            for name in computed:
                latest = max(read[name], default=_Pos(0, 0))
                for expr in unread.pop(name):
                    for mark in _parts(expr):
                        read[mark.key].append(min(latest, mark.pos))
        return {key: tuple(positions) for key, positions in read.items()}

    def _collect_top_level_appends(self, statements: Sequence[ast.stmt]) -> None:
        for statement in statements:
            self._collect_append_statement(statement)

    def _collect_loop_appends(self, statements: Sequence[ast.stmt]) -> None:
        for statement in statements:
            self._collect_append_statement(statement)
            if _can_skip_loop_iteration(statement):
                break

    def _collect_append_statement(self, statement: ast.stmt) -> None:
        match statement:
            case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr="append"))):
                position = _node_pos(statement)
                if name not in self._appended_at and self._append_target_is_safe(name, position):
                    self._appended_at[name] = position
            case ast.For(iter=iterable, body=body) if self._has_elements(iterable, frozenset(), check=statement):
                self._collect_loop_appends(body)
            case ast.With(body=body) | ast.AsyncWith(body=body) if self._skipped is not None:
                self._collect_top_level_appends(body)
            case _:
                pass

    def _append_target_is_safe(self, name: str, append_pos: _Pos) -> bool:
        if name in self._multi_target_names or name in self._context.binding_inventory.external_bindings:
            return False
        match self._value_bindings(name):
            case []:
                return True
            case [ast.Name() as binding]:
                return _node_pos(binding) < append_pos
            case [_]:
                return True
            case _:
                return False

    def proves_elements(self, claim: _Claim) -> bool:
        [clause] = claim.generator.generators
        if clause.ifs:
            return False
        return self.always_has_elements(clause.iter, check=claim.check) or (
            self._is_unshadowed_builtin(claim.check, "all")
            and self._is_grouped_bucket_with_elements(clause.iter, check=claim.check)
        )

    def proves_iterations(self, claim: _LoopClaim) -> bool:
        items, loop = claim.loop.iter, claim.loop
        return (
            self.always_has_elements(items, check=loop)
            or self._is_grouped_bucket_with_elements(items, check=loop)
            or any(ast.dump(ast.Name(name, ast.Load())) in self._read for name in claim.changed)
        )

    def always_has_elements(self, items: ast.expr, *, check: ast.stmt) -> bool:
        return self._has_elements(items, frozenset(), check=check)

    def _is_grouped_bucket_with_elements(self, items: ast.expr, *, check: ast.stmt) -> bool:
        match items:
            case ast.Subscript(value=ast.Name() as owner, slice=key) if not isinstance(key, ast.Slice):
                return self._grouped_bucket_has_elements(owner, check=check)
            case _:
                return False

    def _has_elements(self, items: ast.expr, seen: frozenset[str], *, check: ast.stmt) -> bool:
        if isinstance(items, ast.Name):
            if (last_prior := self._last_shrink_before(items.id, check)) is not None:
                return self._has_telling_read_after(items, last_prior, check)
            if self._is_one_shot(items) and not self._is_fresh_one_shot_read(items, check):
                return False
        if ast.dump(items) in self._read or self._is_fixed_table(items):
            return True
        match items:
            case ast.Name():
                return self._name_has_elements(items, seen, check=check)
            case ast.Attribute(value=ast.Name(id=owner), attr="model_fields"):
                return _is_constant_or_class(owner)
            case ast.Attribute(attr=name):
                return _is_constant_or_class(name)
            case ast.Constant(value=str(text)):
                return bool(text)
            case ast.Tuple(elts=elements) | ast.List(elts=elements) | ast.Set(elts=elements):
                return self._any_element(elements, seen, check=check)
            case ast.Dict(keys=keys):
                return any(key is not None for key in keys)
            case (
                ast.ListComp(generators=clauses)
                | ast.SetComp(generators=clauses)
                | ast.GeneratorExp(generators=clauses)
                | ast.DictComp(generators=clauses)
            ):
                return all(not clause.ifs and self._has_elements(clause.iter, seen, check=check) for clause in clauses)
            case ast.Subscript(value=value, slice=ast.Slice()):
                if (
                    isinstance(value, ast.Name)
                    and (last_prior := self._last_shrink_before(value.id, check)) is not None
                ):
                    return self._has_telling_read_after(value, last_prior, check)
                return ast.dump(value) in self._read
            case ast.BinOp(left=left, op=ast.Add() | ast.BitOr(), right=right):
                return any(self._has_elements(side, seen, check=check) for side in (left, right))
            case ast.BinOp(left=left, op=ast.Mult(), right=right):
                return self._repeated_has_elements(left, right, seen, check=check)
            case ast.Await(value=value):
                return self._has_elements(value, seen, check=check)
            case ast.Call():
                return self._call_has_elements(items, seen, check=check)
            case _:
                return False

    def _is_fixed_table(self, items: ast.expr) -> bool:
        nodes = tuple(walk_ast(items))
        names = [node for node in nodes if isinstance(node, ast.Name)]
        outside = {node.id for node in names} - {node.id for node in names if isinstance(node.ctx, ast.Store)}
        return (
            bool(outside)
            and all(_is_constant_or_class(name) and name not in self._function_bindings for name in outside)
            and not any(isinstance(node, ast.Call | ast.Await) for node in nodes)
        )

    def _last_shrink_before(self, name: str, check: ast.stmt) -> _Pos | None:
        check_pos = _node_pos(check)
        latest: _Pos | None = None
        for event in self._shrink_events.get(name, ()):
            if event.start == _UNBOUNDED_POS or event.start <= check_pos <= event.end:
                return _UNBOUNDED_POS
            if event.end < check_pos and (latest is None or event.end > latest):
                latest = event.end
        return latest

    def _has_telling_read_after(self, node: ast.Name, last_prior: _Pos, check: ast.stmt) -> bool:
        if last_prior == _UNBOUNDED_POS:
            return False
        check_pos = _node_pos(check)
        events = self._shrink_events.get(node.id, ())
        next_shrink = min((event.start for event in events if event.start > last_prior), default=_UNBOUNDED_POS)
        growth = self._growth_positions.get(node.id, ())
        for pos in self._read_positions.get(ast.dump(node), ()):
            if not (last_prior < pos < next_shrink):
                continue
            if pos < check_pos or not any(check_pos < grow_pos < pos for grow_pos in growth):
                return True
        return False

    def _repeated_has_elements(self, left: ast.expr, right: ast.expr, seen: frozenset[str], *, check: ast.stmt) -> bool:
        if (count := _literal_int(right)) is not None:
            return count > 0 and self._has_elements(left, seen, check=check)
        if (count := _literal_int(left)) is not None:
            return count > 0 and self._has_elements(right, seen, check=check)
        return False

    def _name_has_elements(self, node: ast.Name, seen: frozenset[str], *, check: ast.stmt) -> bool:
        name = node.id
        if self._last_shrink_before(name, check) is not None:
            return False
        if _is_constant_or_class(name) or (
            (appended_pos := self._appended_at.get(name)) is not None and appended_pos < _node_pos(node)
        ):
            return True
        match self._values.get(name):
            case [value] if name not in seen and self._single_local_assignment(name):
                if self._is_one_shot(value) and not self._is_fresh_one_shot_read(node, check):
                    return False
                return self._has_elements(value, seen | {name}, check=check)
            case None if isinstance(self._function_bindings.get(name, (None,))[0], ast.arg):
                return self._helper_has_elements(name)
            case _:
                return False

    def _helper_has_elements(self, name: str) -> bool:
        named = [helper for helper in self._context.nodes(ast.FunctionDef, ast.AsyncFunctionDef) if helper.name == name]
        if len(named) != 1 or name in self._helpers:
            return False
        [helper] = named
        answers = [
            (statement, answer)
            for statement in _own_nodes(helper)
            if isinstance(statement, ast.Return | ast.Expr) and (answer := _answer(statement)) is not None
        ]
        evidence = _Evidence(self._context, helper, skipped=None, helpers=self._helpers | {name})
        return bool(answers) and all(
            evidence.always_has_elements(answer, check=statement) for statement, answer in answers
        )

    def _value_bindings(self, name: str) -> list[ast.AST]:
        return [
            binding
            for binding in self._function_bindings.get(name, ())
            if not isinstance(binding, ast.arg) and not self._is_bare_annotation(binding)
        ]

    def _is_bare_annotation(self, binding: ast.AST) -> bool:
        parent = self._context.parents.get(binding)
        return isinstance(parent, ast.AnnAssign) and parent.target is binding and parent.value is None

    def _single_local_assignment(self, name: str) -> bool:
        if name in self._multi_target_names or name in self._context.binding_inventory.external_bindings:
            return False
        return len(self._value_bindings(name)) == 1

    def _is_one_shot(self, expr: ast.expr, seen: frozenset[str] = frozenset()) -> bool:
        match expr:
            case ast.GeneratorExp():
                return True
            case ast.Call(func=ast.Name(id=name)) if name in _ONE_SHOT_BUILTINS:
                return self._is_unshadowed_builtin(expr, name)
            case ast.Call(func=ast.Attribute(value=receiver, attr="map")):
                return self._is_executor(receiver)
            case ast.Name(id=name) if name not in seen and self._single_local_assignment(name):
                match self._values.get(name):
                    case [value]:
                        return self._is_one_shot(value, seen | {name})
                    case _:
                        return False
            case _:
                return False

    def _is_fresh_one_shot_read(self, node: ast.Name, check: ast.stmt) -> bool:
        if self._inside_repeated_context(node) or self._inside_repeated_context(check):
            return False
        limit = max(_node_pos(node), _node_pos(check))
        for other in walk_ast(self._function):
            if other is node or not isinstance(other, ast.Name) or other.id != node.id:
                continue
            if isinstance(other.ctx, ast.Load) and (_node_pos(other) <= limit or self._inside_repeated_context(other)):
                return False
        return True

    def _inside_repeated_context(self, node: ast.AST) -> bool:
        current: ast.AST = node
        parent = self._context.parents.get(current)
        while parent is not None and parent is not self._function:
            match parent:
                case (
                    ast.For() | ast.AsyncFor() | ast.While() | ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda()
                ):
                    return True
                case (
                    ast.ListComp(generators=[first, *_])
                    | ast.SetComp(generators=[first, *_])
                    | ast.DictComp(generators=[first, *_])
                    | ast.GeneratorExp(generators=[first, *_])
                ) if current is not first:
                    return True
                case ast.comprehension(iter=iterable) if current is not iterable:
                    return True
                case _:
                    pass
            current = parent
            parent = self._context.parents.get(current)
        return False

    def _call_has_elements(self, call: ast.Call, seen: frozenset[str], *, check: ast.stmt) -> bool:
        match call:
            case ast.Call(func=ast.Name(id="range")):
                return self._is_non_empty_range(call)
            case ast.Call(func=ast.Name(id="map"), args=[_, _, *_] as arguments, keywords=keywords):
                return (
                    not self._has_runtime_patch
                    and self._is_unshadowed_builtin(call, "map")
                    and self._map_args_have_elements(arguments, keywords, _BUILTIN_MAP_KEYWORDS, seen, check=check)
                )
            case ast.Call(
                func=ast.Attribute(value=receiver, attr="map"), args=[_, _, *_] as arguments, keywords=keywords
            ):
                return (
                    not self._has_runtime_patch
                    and self._is_executor(receiver)
                    and self._map_args_have_elements(arguments, keywords, _EXECUTOR_MAP_KEYWORDS, seen, check=check)
                )
            case ast.Call(func=ast.Name(id="zip"), args=[_, *_] as arguments, keywords=keywords):
                return self._zip_call_has_elements(call, arguments, keywords, seen, check=check)
            case ast.Call(func=ast.Name(id="iter"), args=[argument], keywords=[]):
                return self._is_unshadowed_builtin(call, "iter") and self._has_elements(argument, seen, check=check)
            case ast.Call(func=ast.Name(id=name), args=[argument, *_]) if name in _SAME_ELEMENTS and name != "iter":
                return self._is_unshadowed_builtin(call, name) and self._has_elements(argument, seen, check=check)
            case ast.Call(func=ast.Attribute(value=value, attr=name), args=[]) if name in _VIEWS:
                return self._has_elements(value, seen, check=check)
            case ast.Call(func=ast.Name(id="gather") | ast.Attribute(attr="gather"), args=arguments):
                return self._any_element(arguments, seen, check=check)
            case ast.Call(func=ast.Name(id="product") | ast.Attribute(attr="product"), args=[_, *_] as arguments):
                return all(self._has_elements(argument, seen, check=check) for argument in arguments)
            case ast.Call(func=ast.Name(id="permutations") | ast.Attribute(attr="permutations"), args=[_], keywords=[]):
                return True
            case ast.Call(func=ast.Name(id=name) | ast.Attribute(attr=name)):
                return name not in self._function_bindings and self._helper_has_elements(name)
            case _:
                return False

    def _map_args_have_elements(
        self,
        arguments: Sequence[ast.expr],
        keywords: Sequence[ast.keyword],
        allowed_keywords: frozenset[str],
        seen: frozenset[str],
        *,
        check: ast.stmt,
    ) -> bool:
        return (
            not any(isinstance(argument, ast.Starred) for argument in arguments)
            and all(keyword.arg in allowed_keywords for keyword in keywords)
            and all(self._has_elements(argument, seen, check=check) for argument in arguments[1:])
        )

    def _zip_call_has_elements(
        self,
        call: ast.Call,
        arguments: Sequence[ast.expr],
        keywords: Sequence[ast.keyword],
        seen: frozenset[str],
        *,
        check: ast.stmt,
    ) -> bool:
        raises_when_shorter = any(_is_true(keyword.value) for keyword in keywords)
        enough = any if raises_when_shorter else all
        return (
            self._is_unshadowed_builtin(call, "zip")
            and all(keyword.arg in _BUILTIN_MAP_KEYWORDS for keyword in keywords)
            and enough(self._has_elements(argument, seen, check=check) for argument in arguments)
        )

    def _is_non_empty_range(self, call: ast.Call) -> bool:
        if call.keywords or not self._is_unshadowed_builtin(call, "range"):
            return False
        match call.args:
            case [stop_arg]:
                if (stop := self._known_int(stop_arg)) is not None:
                    return stop > 0
                return self._is_unbound_constant(stop_arg)
            case [start_arg, stop_arg]:
                start = self._known_int(start_arg)
                stop = self._known_int(stop_arg)
                if start is not None and stop is not None:
                    return stop > start
                return start == 0 and self._is_unbound_constant(stop_arg)
            case [start_arg, stop_arg, step_arg]:
                start = self._known_int(start_arg)
                stop = self._known_int(stop_arg)
                step = self._known_int(step_arg)
                if start is not None and stop is not None and step is not None:
                    return (step > 0 and stop > start) or (step < 0 and stop < start)
                return False
            case _:
                return False

    def _known_int(self, node: ast.expr) -> int | None:
        if (value := _literal_int(node)) is not None:
            return value
        if not isinstance(node, ast.Name) or self._shadowed_inside_function(node, node.id):
            return None
        if (bindings := self._function_bindings.get(node.id)) is not None:
            real_bindings = [b for b in bindings if not self._is_bare_annotation(b)]
            if node.id not in self._context.binding_inventory.external_bindings and len(real_bindings) == 1:
                match self._values.get(node.id):
                    case [assigned]:
                        return _literal_int(assigned)
                    case _:
                        pass
            return None
        return self._module_constant_int(node.id)

    def _module_constant_int(self, name: str) -> int | None:
        tree = self._context.tree
        inventory = self._context.binding_inventory
        if tree is None or inventory.wildcard or name in inventory.external_bindings:
            return None
        match inventory.bindings.get(tree, {}).get(name):
            case [ast.Name() as binding]:
                parent = self._context.parents.get(binding)
                if parent is None or self._context.parents.get(parent) is not tree:
                    return None
                match parent:
                    case ast.Assign(targets=targets, value=value) if any(target is binding for target in targets):
                        return _literal_int(value)
                    case ast.AnnAssign(target=target, value=ast.expr() as value) if target is binding:
                        return _literal_int(value)
                    case _:
                        return None
            case _:
                return None

    def _is_unbound_constant(self, node: ast.expr) -> bool:
        if not (
            isinstance(node, ast.Name)
            and _is_constant_or_class(node.id)
            and node.id not in self._function_bindings
            and not self._shadowed_inside_function(node, node.id)
        ):
            return False
        inventory = self._context.binding_inventory
        if inventory.wildcard or node.id in inventory.external_bindings:
            return False
        module_bindings = inventory.bindings.get(self._context.tree, {}).get(node.id)
        if module_bindings is None:
            return True
        return len(module_bindings) == 1 and isinstance(module_bindings[0], ast.alias)

    def _is_executor(self, receiver: ast.expr) -> bool:
        match receiver:
            case ast.Call():
                return self._is_executor_constructor(receiver)
            case ast.Name(id=name):
                return self._is_single_executor_binding(receiver, name)
            case _:
                return False

    def _is_executor_constructor(self, call: ast.Call) -> bool:
        return (
            self._context.module_imports.resolved_qualified_name(call.func) in _EXECUTOR_CLASSES
            and _direct_import(self._context, self._function, call.func)
            and not self._shadowed_inside_function(call.func, root_name(call.func))
        )

    def _is_single_executor_binding(self, receiver: ast.Name, name: str) -> bool:
        if name in self._context.binding_inventory.external_bindings or self._shadowed_inside_function(receiver, name):
            return False
        real_bindings = [b for b in self._function_bindings.get(name, ()) if not self._is_bare_annotation(b)]
        match real_bindings:
            case [ast.Name() as binding]:
                source = self._executor_binding_source(binding)
                return (
                    isinstance(source, ast.Call)
                    and self._is_executor_constructor(source)
                    and self._executor_reads_are_safe(name)
                )
            case _:
                return False

    def _executor_binding_source(self, binding: ast.Name) -> ast.expr | None:
        parent = self._context.parents.get(binding)
        match parent:
            case ast.withitem(context_expr=source, optional_vars=target) if target is binding and isinstance(
                self._context.parents.get(parent), ast.With
            ):
                return source
            case ast.Assign(targets=[target], value=source) if target is binding:
                return source
            case ast.AnnAssign(target=target, value=ast.expr() as source) if target is binding:
                return source
            case _:
                return None

    def _executor_reads_are_safe(self, name: str) -> bool:
        for node in walk_ast(self._function):
            if not (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)):
                continue
            parent = self._context.parents.get(node)
            match parent:
                case ast.Attribute(value=owner, attr=attr, ctx=ast.Load()) if owner is node and not attr.startswith(
                    "__"
                ):
                    continue
                case ast.withitem(context_expr=expr, optional_vars=None) if expr is node and isinstance(
                    self._context.parents.get(parent), ast.With
                ):
                    continue
                case _:
                    return False
        return True

    def _shadowed_inside_function(self, node: ast.AST, name: str | None) -> bool:
        if name is None:
            return True
        inventory = self._context.binding_inventory
        scope = inventory.scope(node)
        while scope is not None and scope is not self._function and scope is not self._context.tree:
            if name in inventory.bindings.get(scope, {}):
                return True
            scope = inventory.scope(scope)
        return False

    def _is_unshadowed_builtin(self, node: ast.AST, name: str) -> bool:
        inventory = self._context.binding_inventory
        return (
            not inventory.wildcard
            and name not in inventory.external_bindings
            and name not in self._function_bindings
            and not self._shadowed_inside_function(node, name)
            and self._context.module_imports.builtin_is_unshadowed(name)
        )

    def _any_element(self, elements: Sequence[ast.expr], seen: frozenset[str], *, check: ast.stmt) -> bool:
        return any(
            not isinstance(element, ast.Starred) or self._has_elements(element.value, seen, check=check)
            for element in elements
        )

    def _grouped_bucket_has_elements(self, owner: ast.Name, *, check: ast.stmt) -> bool:
        name = owner.id
        if (
            _looks_mangled(name)
            or self._is_unsafe_test_container()
            or self._has_runtime_patch
            or self._shadowed_inside_function(owner, name)
            or self._may_suppress_key_error(check)
        ):
            return False
        call = self._single_local_call_assignment(name, before=check)
        if call is None or not isinstance(call.func, ast.Name):
            return False
        helper = self._resolve_grouping_helper(call.func)
        if (
            helper is None
            or not _is_non_empty_grouping_helper(self._context, helper)
            or not self._grouped_dict_reads_are_safe(name)
        ):
            return False
        return (
            not _has_module_runtime_patch(self._context)
            and not _has_module_attribute_mutation(self._context, helper.name)
            and not dynamic_namespace_access(
                self._context.nodes(ast.AST), self._context.module_imports, self._context.parents
            )
        )

    def _is_unsafe_test_container(self) -> bool:
        tree = self._context.tree
        inventory = self._context.binding_inventory
        if (
            self._function.decorator_list
            or self._is_rebound_or_mutated_definition(self._function)
            or (tree is not None and "pytestmark" in inventory.bindings.get(tree, {}))
            or any(_may_mark_xfail(self._context, attribute) for attribute in self._context.nodes(ast.Attribute))
        ):
            return True
        parent = self._context.parents.get(self._function)
        while parent is not None:
            if isinstance(parent, ast.ClassDef) and self._is_unsafe_enclosing_class(parent):
                return True
            parent = self._context.parents.get(parent)
        return False

    def _is_unsafe_enclosing_class(self, owner: ast.ClassDef) -> bool:
        inventory = self._context.binding_inventory
        return bool(
            owner.decorator_list
            or owner.bases
            or owner.keywords
            or "pytestmark" in inventory.bindings.get(owner, {})
            or self._is_rebound_or_mutated_definition(owner)
        )

    def _is_rebound_or_mutated_definition(self, definition: _Function | ast.ClassDef) -> bool:
        inventory = self._context.binding_inventory
        defining_scope = inventory.scope(definition)
        name = definition.name
        if (
            len(inventory.bindings.get(defining_scope, {}).get(name, ())) != 1
            or name in inventory.external_bindings
            or name in inventory.mutated
            or any(attribute.attr == name for attribute in self._context.nodes(ast.Attribute))
        ):
            return True
        if isinstance(definition, ast.ClassDef):
            return any(
                isinstance(node.ctx, ast.Load) and node.id == name and not self._is_attr_load_owner(node)
                for node in self._context.nodes(ast.Name)
            )
        return any(isinstance(node.ctx, ast.Load) and node.id == name for node in self._context.nodes(ast.Name))

    def _is_attr_load_owner(self, node: ast.Name) -> bool:
        parent = self._context.parents.get(node)
        return isinstance(parent, ast.Attribute) and parent.value is node and isinstance(parent.ctx, ast.Load)

    def _may_suppress_key_error(self, check: ast.stmt) -> bool:
        parent = self._context.parents.get(check)
        while parent is not None and parent is not self._function:
            if isinstance(parent, ast.Try | ast.TryStar | ast.With | ast.AsyncWith):
                return True
            parent = self._context.parents.get(parent)
        return False

    def _single_local_call_assignment(self, name: str, *, before: ast.stmt) -> ast.Call | None:
        if name in self._multi_target_names or name in self._context.binding_inventory.external_bindings:
            return None
        all_bindings = self._function_bindings.get(name, ())
        if any(isinstance(binding, ast.arg) for binding in all_bindings):
            return None
        match self._value_bindings(name):
            case [ast.Name() as binding]:
                parent = self._context.parents.get(binding)
                match parent:
                    case ast.Assign(targets=[target], value=ast.Call() as call) if target is binding:
                        stmt: ast.stmt = parent
                    case ast.AnnAssign(target=target, value=ast.Call() as call) if target is binding:
                        stmt = parent
                    case _:
                        return None
                return call if _node_pos(stmt) < _node_pos(before) else None
            case _:
                return None

    def _mangled_private_name(self, name: str) -> str | None:
        owner = self._context.parents.get(self._function)
        if not isinstance(owner, ast.ClassDef) or not name.startswith("__") or name.endswith("__"):
            return None
        return f"_{owner.name.lstrip('_')}{name}"

    def _resolve_grouping_helper(self, callee: ast.Name) -> ast.FunctionDef | None:
        name = callee.id
        tree = self._context.tree
        inventory = self._context.binding_inventory
        private_name = _looks_mangled(name) or self._mangled_private_name(name) is not None
        if (
            tree is None
            or inventory.wildcard
            or private_name
            or any(name in scope for scope in (inventory.mutated, inventory.external_bindings, self._function_bindings))
            or self._shadowed_inside_function(callee, name)
        ):
            return None
        match inventory.bindings.get(tree, {}).get(name):
            case [ast.FunctionDef() as helper] if (
                self._context.parents.get(helper) is tree and not helper.decorator_list
            ):
                return helper
            case _:
                return None

    def _grouped_dict_reads_are_safe(self, name: str) -> bool:
        alternate = self._mangled_private_name(name)
        if alternate is not None and alternate in (
            self._function_bindings.keys() | self._context.binding_inventory.external_bindings
        ):
            return False
        for node in walk_ast(self._function):
            if isinstance(node, ast.Name) and node.id == alternate:
                return False
            if not (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)):
                continue
            if self._inside_nested_callable(node):
                return False
            parent = self._context.parents.get(node)
            match parent:
                case ast.Subscript(value=owner, slice=key, ctx=ast.Load()) if owner is node and not isinstance(
                    key, ast.Slice
                ):
                    if not self._grouped_bucket_read_is_safe(parent):
                        return False
                case _:
                    return False
        return True

    def _inside_nested_callable(self, node: ast.AST) -> bool:
        parent = self._context.parents.get(node)
        while parent is not None and parent is not self._function:
            if isinstance(parent, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
                return True
            parent = self._context.parents.get(parent)
        return False

    def _grouped_bucket_read_is_safe(self, bucket: ast.Subscript) -> bool:
        parent = self._context.parents.get(bucket)
        match parent:
            case ast.Subscript(value=owner, ctx=ast.Load()) if owner is bucket:
                return True
            case ast.For(iter=iterable) | ast.AsyncFor(iter=iterable) | ast.comprehension(iter=iterable) if (
                iterable is bucket
            ):
                return True
            case ast.Starred(value=owner, ctx=ast.Load()) if owner is bucket:
                container = self._context.parents.get(parent)
                return isinstance(container, ast.Set) or (
                    isinstance(container, ast.List | ast.Tuple) and isinstance(container.ctx, ast.Load)
                )
            case _:
                return False


def _shrink_events(
    context: PythonFileContext, function: _Function, values: defaultdict[str, list[ast.expr]]
) -> dict[str, tuple[_ShrinkEvent, ...]]:
    shrunk: defaultdict[str, set[_ShrinkEvent]] = defaultdict(set)
    for node in walk_ast(function):
        match node:
            case ast.Attribute(value=ast.Name(id=name), attr=attr) if attr in _SHRINKING_METHODS:
                parent = context.parents.get(node)
                if isinstance(parent, ast.Call) and parent.func is node:
                    shrunk[name].add(_shrink_event(context, function, parent))
                else:
                    shrunk[name].add(_UNBOUNDED_EVENT)
            case ast.Call(func=ast.Attribute(value=owner, attr=attr), args=[ast.Name(id=arg_name), *_]) if (
                attr in _SHRINKING_METHODS and (attr == "clear" or _is_container_type(owner))
            ):
                shrunk[arg_name].add(_shrink_event(context, function, node))
            case ast.Subscript(value=ast.Name(id=name), ctx=ast.Del()):
                shrunk[name].add(_shrink_event(context, function, node))
            case ast.Subscript(value=ast.Name(id=name), slice=ast.Slice(), ctx=ast.Store()):
                shrunk[name].add(_shrink_event(context, function, node))
            case _:
                pass

    return _propagate_positions(shrunk, values)


def _growth_positions(function: _Function, values: defaultdict[str, list[ast.expr]]) -> dict[str, tuple[_Pos, ...]]:
    grown: defaultdict[str, set[_Pos]] = defaultdict(set)
    for node in walk_ast(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=attr)) if attr in _GROWING_METHODS:
                grown[name].add(_node_pos(node))
            case ast.AugAssign(target=ast.Name(id=name)):
                grown[name].add(_node_pos(node))
            case _:
                pass
    return _propagate_positions(grown, values)


def _propagate_positions[ItemT: _Pos | _ShrinkEvent](
    positions: defaultdict[str, set[ItemT]], values: defaultdict[str, list[ast.expr]]
) -> dict[str, tuple[ItemT, ...]]:
    alias_pairs = [
        (target, assigned.id)
        for target, assigned_values in values.items()
        for assigned in assigned_values
        if isinstance(assigned, ast.Name)
    ]
    while any(_sync_alias_positions(positions, target=target, source=source) for target, source in alias_pairs):
        pass
    return {name: tuple(sorted(found)) for name, found in positions.items() if found}


def _sync_alias_positions[ItemT: _Pos | _ShrinkEvent](
    positions: defaultdict[str, set[ItemT]], *, target: str, source: str
) -> bool:
    changed = False
    target_pos = positions.get(target)
    source_pos = positions.get(source)
    if target_pos and (source_pos is None or not target_pos.issubset(source_pos)):
        positions[source].update(target_pos)
        changed = True
    if source_pos and (target_pos is None or not source_pos.issubset(target_pos)):
        positions[target].update(source_pos)
        changed = True
    return changed


def _shrink_event(context: PythonFileContext, function: _Function, node: ast.expr) -> _ShrinkEvent:
    outer_loop: ast.For | ast.AsyncFor | ast.While | None = None
    parent = context.parents.get(node)
    while parent is not None and parent is not function:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda():
                return _UNBOUNDED_EVENT
            case ast.For() | ast.AsyncFor() | ast.While():
                outer_loop = parent
            case _:
                pass
        parent = context.parents.get(parent)
    if outer_loop is not None:
        return _ShrinkEvent(
            _node_pos(outer_loop),
            _Pos(outer_loop.end_lineno or outer_loop.lineno, outer_loop.end_col_offset or outer_loop.col_offset),
        )
    return _ShrinkEvent(_node_pos(node), _node_pos(node))


def _node_pos(node: ast.stmt | ast.expr) -> _Pos:
    return _Pos(node.lineno, node.col_offset)


def _is_container_type(owner: ast.expr) -> bool:
    match owner:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name in _CONTAINER_TYPES
        case _:
            return False


def _has_runtime_patch(context: PythonFileContext, function: _Function) -> bool:
    roots: list[ast.AST] = [function]
    parent = context.parents.get(function)
    if isinstance(parent, ast.ClassDef):
        roots.extend(parent.decorator_list)
    for root in roots:
        for node in walk_ast(root):
            if isinstance(node, ast.Call) and _is_runtime_patch_call(context, node):
                return True
    return False


def _may_mark_xfail(context: PythonFileContext, attribute: ast.Attribute) -> bool:
    if attribute.attr not in {"add_marker", "applymarker"}:
        return attribute.attr == "pytestmark"
    call = context.parents.get(attribute)
    if not isinstance(call, ast.Call) or call.func is not attribute:
        return True
    marker = call_argument(call, 0, "marker")
    if isinstance(marker, ast.Constant) and isinstance(marker.value, str):
        return marker.value == "xfail"
    mark = marker.func if isinstance(marker, ast.Call) else marker
    return not (
        isinstance(mark, ast.Attribute)
        and mark.attr != "xfail"
        and context.module_imports.resolved_qualified_name(mark.value) == "pytest.mark"
    )


def _has_module_runtime_patch(context: PythonFileContext) -> bool:
    patch_names = _imported_patch_names(context) | {"setattr", "delattr", "MonkeyPatch"}
    return (
        any(attribute.attr in _MODULE_PATCH_ATTRS for attribute in context.nodes(ast.Attribute))
        or any(arg.arg in _PATCH_ARG_NAMES for arg in context.nodes(ast.arg))
        or any(isinstance(node.ctx, ast.Load) and node.id in patch_names for node in context.nodes(ast.Name))
        or any(_is_runtime_patch_call(context, call) for call in context.nodes(ast.Call))
    )


def _imported_patch_names(context: PythonFileContext) -> set[str]:
    names: set[str] = set()
    for node in context.nodes(ast.Import, ast.ImportFrom):
        match node:
            case ast.Import(names=aliases):
                names.update(alias.asname or "unittest" for alias in aliases if alias.name == "unittest.mock")
            case ast.ImportFrom(module=module, names=aliases):
                names.update(bound for alias in aliases if (bound := _imported_patch_alias(module, alias)) is not None)
    return names


def _imported_patch_alias(module: str | None, alias: ast.alias) -> str | None:
    if alias.name in {"patch", "MonkeyPatch"} or (
        module is not None and alias.name in _PATCH_IMPORT_SYMBOLS.get(module, ())
    ):
        return alias.asname or alias.name
    return None


def _has_module_attribute_mutation(context: PythonFileContext, name: str) -> bool:
    return any(
        attribute.attr == "__dict__" or (attribute.attr == name and isinstance(attribute.ctx, ast.Store | ast.Del))
        for attribute in context.nodes(ast.Attribute)
    )


def _looks_mangled(name: str) -> bool:
    return name.startswith("_") and "__" in name.lstrip("_") and not name.endswith("__")


def _is_non_empty_grouping_helper(context: PythonFileContext, helper: ast.FunctionDef) -> bool:
    if not helper.body:
        return False
    match helper.body[-1]:
        case ast.Return(value=ast.Name(id=buckets_name, ctx=ast.Load()) as return_value) as return_stmt:
            pass
        case _:
            return False
    inventory = context.binding_inventory
    if _looks_mangled(buckets_name) or (targets := _find_grouping_targets(helper.body[:-1], buckets_name)) is None:
        return False
    return (
        inventory.bindings.get(helper, {}).get(buckets_name) == (targets.init,)
        and not any(
            isinstance(node, ast.Yield | ast.YieldFrom) or (isinstance(node, ast.Return) and node is not return_stmt)
            for node in _own_nodes(helper)
        )
        and not _has_disallowed_bucket_use(helper, buckets_name, {targets.init, targets.loop, return_value})
    )


def _find_grouping_targets(statements: Sequence[ast.stmt], buckets_name: str) -> _GroupingTargets | None:
    init_index: int | None = None
    init_target: ast.Name | None = None
    loop_index: int | None = None
    loop_target: ast.Name | None = None
    for index, statement in enumerate(statements):
        if (found_init := _empty_dict_init(statement, buckets_name)) is not None:
            if init_target is not None:
                return None
            init_index, init_target = index, found_init
        elif (found_loop := _setdefault_append_loop(statement, buckets_name)) is not None:
            if loop_target is not None:
                return None
            loop_index, loop_target = index, found_loop
    if (
        init_index is None
        or init_target is None
        or loop_index is None
        or loop_target is None
        or init_index >= loop_index
    ):
        return None
    return _GroupingTargets(init=init_target, loop=loop_target)


def _has_disallowed_bucket_use(helper: ast.FunctionDef, buckets_name: str, allowed_names: Collection[ast.Name]) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == buckets_name and node not in allowed_names)
        or (isinstance(node, ast.Nonlocal) and buckets_name in node.names)
        for node in walk_ast(helper)
    )


def _empty_dict_init(statement: ast.stmt, name: str) -> ast.Name | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id=target_name) as target], value=ast.Dict(keys=[], values=[])) if (
            target_name == name
        ):
            return target
        case ast.AnnAssign(target=ast.Name(id=target_name) as target, value=ast.Dict(keys=[], values=[])) if (
            target_name == name
        ):
            return target
        case _:
            return None


def _setdefault_append_loop(statement: ast.stmt, name: str) -> ast.Name | None:
    match statement:
        case ast.For(
            orelse=[],
            body=[
                ast.Expr(
                    value=ast.Call(
                        func=ast.Attribute(
                            value=ast.Call(
                                func=ast.Attribute(
                                    value=ast.Name(id=target_name, ctx=ast.Load()) as target, attr="setdefault"
                                ),
                                args=[key_arg, ast.List(elts=[])],
                                keywords=[],
                            ),
                            attr="append",
                        ),
                        args=[value_arg],
                        keywords=[],
                    )
                )
            ],
        ) if target_name == name and not isinstance(key_arg, ast.Starred) and not isinstance(value_arg, ast.Starred):
            return target
        case _:
            return None


def _is_runtime_patch_call(context: PythonFileContext, call: ast.Call) -> bool:
    if context.module_imports.resolved_qualified_name(call.func) == "unittest.mock.patch":
        return True
    match call.func:
        case ast.Name(id=name):
            return name in _PATCH_CALL_NAMES
        case ast.Attribute(attr=attr) if attr in _PATCH_METHOD_ATTRS:
            return True
        case ast.Attribute(value=owner, attr="patch"):
            return _is_mock_owner(owner)
        case ast.Attribute(value=owner, attr=attr) if attr in _PATCH_SUBATTRS:
            return _is_patch_owner(context, owner)
        case _:
            return False


def _is_mock_owner(owner: ast.expr) -> bool:
    match owner:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            lowered = name.lower()
            return lowered in _MOCK_OWNER_NAMES or lowered.endswith(("mock", "mocker"))
        case _:
            return False


def _is_patch_owner(context: PythonFileContext, owner: ast.expr) -> bool:
    if context.module_imports.resolved_qualified_name(owner) == "unittest.mock.patch":
        return True
    match owner:
        case ast.Name(id="patch"):
            return True
        case ast.Attribute(value=base, attr="patch"):
            return _is_mock_owner(base)
        case _:
            return False


def _literal_int(node: ast.expr) -> int | None:
    match node:
        case ast.Constant(value=value) if type(value) is int:
            return value
        case ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=value)) if type(value) is int:
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=value)) if type(value) is int:
            return -value
        case _:
            return None


def _is_constant_or_class(name: str) -> bool:
    return name.lstrip("_")[:1].isupper()


def _is_true(value: ast.expr) -> bool:
    return isinstance(value, ast.Constant) and value.value is True


def _answer(statement: ast.Return | ast.Expr) -> ast.expr | None:
    match statement:
        case ast.Return(value=value) | ast.Expr(value=ast.Yield(value=value)):
            return value
        case _:
            return None


def _read_expressions(function: _Function, skipped: ast.For | None) -> Iterator[_ReadMark]:
    inside = frozenset(walk_ast(skipped)) if skipped is not None else frozenset[ast.AST]()
    for node in walk_ast(function):
        if node in inside:
            continue
        match node:
            case ast.Assert(test=test):
                yield from _parts(*_telling_conditions(test))
            case ast.If(test=test) | ast.IfExp(test=test):
                yield from _parts(test)
            case ast.Call(func=ast.Attribute(attr=name), args=arguments) if name in _TELLING_ASSERTS:
                yield from _parts(*arguments)
            case ast.Call(func=ast.Attribute(attr="assertTrue"), args=[condition, *_]):
                yield from _parts(*_telling_conditions(condition))
            case ast.Call(func=ast.Name(id="max" | "min" | "next"), args=[value]):
                yield from _parts(value)
            case ast.Subscript(value=value, slice=ast.Constant(value=int()) | ast.UnaryOp(), ctx=ast.Load()):
                yield _ReadMark(ast.dump(value), _node_pos(value))
            case ast.Assign(targets=[ast.Tuple(elts=targets) | ast.List(elts=targets)], value=value) if any(
                not isinstance(target, ast.Starred) for target in targets
            ):
                yield from _parts(value)
            case _:
                pass


def _own_nodes(node: ast.AST) -> Iterator[ast.AST]:
    for child in children(node):
        if not isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef | ast.Lambda):
            yield child
            yield from _own_nodes(child)


def _can_skip_loop_iteration(node: ast.AST) -> bool:
    match node:
        case ast.Break() | ast.Continue():
            return True
        case (
            ast.For()
            | ast.AsyncFor()
            | ast.While()
            | ast.FunctionDef()
            | ast.AsyncFunctionDef()
            | ast.ClassDef()
            | ast.Lambda()
        ):
            return False
        case _:
            return any(_can_skip_loop_iteration(child) for child in children(node))


def _parts(*conditions: ast.expr) -> Iterator[_ReadMark]:
    for condition in conditions:
        yield from (
            _ReadMark(ast.dump(part), _node_pos(part)) for part in walk_ast(condition) if isinstance(part, ast.expr)
        )


def _telling_conditions(condition: ast.expr) -> Iterator[ast.expr]:
    match condition:
        case ast.BoolOp(op=ast.And(), values=values):
            for value in values:
                yield from _telling_conditions(value)
        case (
            ast.Call(func=ast.Name(id="all" | "isinstance"))
            | ast.UnaryOp(op=ast.Not())
            | ast.Compare(ops=[ast.IsNot() | ast.NotIn()])
        ):
            return
        case _:
            yield condition


def _runs_for_many_inputs(definition: _Function | ast.ClassDef) -> bool:
    return any(
        isinstance(node, ast.Attribute | ast.Name)
        and (node.attr if isinstance(node, ast.Attribute) else node.id) in {"given", "parametrize"}
        for decorator in definition.decorator_list
        for node in walk_ast(decorator)
    )


def _replacement(claim: _Claim, source: str) -> str | None:
    [clause] = claim.generator.generators
    if claim.expected is None:
        return None
    parts = [claim.value, clause.target, clause.iter, *clause.ifs, claim.expected]
    if (
        clause.is_async
        or not _is_comparable(claim.expected, claim.operator)
        or _is_mutable(claim.value)
        or any(isinstance(part, ast.IfExp | ast.Lambda | ast.NamedExpr) for part in parts)
    ):
        return None
    if isinstance(claim.operator, ast.Is):
        return _identity_replacement(claim.generator)
    value, target, items, *conditions, expected = (on_one_line(part, source) for part in parts)
    if not conditions and value == target and isinstance(clause.target, ast.Name):
        return f"set({items}) == {{{expected}}}"
    kept = "".join(f" if {condition}" for condition in conditions)
    return f"{{{value} for {target} in {items}{kept}}} == {{{expected}}}"


def _identity_replacement(generator: ast.GeneratorExp) -> str | None:
    checks = ast.SetComp(elt=generator.elt, generators=generator.generators)
    try:
        rendered = ast.unparse(checks)
        unchanged = ast.compare(checks, ast.parse(rendered, mode="eval").body)
    except RecursionError, SyntaxError, ValueError:
        return None
    return f"{rendered} == {{True}}" if unchanged else None


def _is_comparable(expected: ast.expr, operator: ast.cmpop) -> bool:
    match expected:
        case ast.Attribute(attr="ANY") | ast.Name(id="ANY"):
            return False
        case ast.Constant() | ast.UnaryOp(operand=ast.Constant()):
            return True
        case ast.Attribute(attr=name):
            return isinstance(operator, ast.Eq) or name.isupper()
        case ast.Name() | ast.Call(func=ast.Name(id="str")):
            return isinstance(operator, ast.Eq)
        case ast.Tuple(elts=elements):
            return isinstance(operator, ast.Eq) and all(_is_comparable(element, operator) for element in elements)
        case _:
            return False


def _is_mutable(value: ast.expr) -> bool:
    match value:
        case ast.List() | ast.Dict() | ast.Set() | ast.ListComp() | ast.DictComp() | ast.SetComp():
            return True
        case ast.Call(func=ast.Name(id=name)):
            return name in {"dict", "list", "set", "sorted"}
        case _:
            return False
