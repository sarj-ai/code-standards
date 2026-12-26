import ast
from collections import defaultdict
from collections.abc import Sequence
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
from sarj_python_lint.rules._ast_names import root_name
from sarj_python_lint.rules._comments import comment_line_numbers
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
_COUNTED: Final = (
    _HEAD + '    assert len(cancelled) == 2\n    assert all(order.status == "cancelled" for order in cancelled)\n'
)
_SAME_ELEMENTS: Final = frozenset(
    {"dict", "enumerate", "frozenset", "iter", "list", "reversed", "set", "sorted", "tuple"}
)
_EQUALITY_ASSERTS: Final = frozenset({"assertCountEqual", "assertEqual", "assertListEqual"})
_PARAMETERIZED: Final = frozenset({"parameterized", "parameterized.parameterized"})
_VIEWS: Final = frozenset({"copy", "items", "keys", "values"})


class _Claim(NamedTuple):
    function: _Function
    check: ast.Assert
    generator: ast.GeneratorExp
    operator: ast.cmpop
    value: ast.expr
    expected: ast.expr


@final
class NoAssertAllOfPossiblyEmpty(Rule):
    id = "no-assert-all-of-possibly-empty"
    code = "SARJ817"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Compare the set of values in a test instead of asserting `all(...)` on what may be empty.",
        rationale=(
            '`assert all(order.status == "cancelled" for order in cancelled)` passes when `cancelled` is empty, so '
            "the test stays green when the code under test returns nothing. "
            '`assert {order.status for order in cancelled} == {"cancelled"}` is as short, fails for an empty result '
            "and shows the wrong values when it fails."
        ),
        remediation=(
            "Compare the set of values with the one expected value, or write `<=` instead of `==` when an empty "
            "result is right too. For identity checks, keep the predicate and compare its results with `{True}`, "
            "as in `assert {row.active is False for row in rows} == {True}`. When the values are not hashable, "
            "compare the whole list. If a filter can legitimately match nothing in some `parameterized.expand` "
            "cases, include the expected matches in each row and assert them explicitly."
        ),
        category=RuleCategory.TESTING,
        autofix=AutofixPolicy.SUGGESTION,
        limitations=(
            (
                "Reports `assert all(value == expected for item in items)`, also with `is`, in a test function of "
                "a `test_*.py` module when exactly one side reads the loop variable. Other conditions (`!=`, `in`, "
                "`isinstance`, truthiness), several `for` clauses and `for` statements are not reported."
            ),
            (
                "Stays silent when the function shows that `items` has elements: an assertion that reads it or "
                "a name computed from it, `items[0]` with a literal index, an unpacking, `min`, `max` or `next`, "
                "`items.append(...)` outside nested functions and loops over unknown items, a non-empty literal, a comprehension over one, an "
                "UPPER_CASE or CapWords name, or an `if` that reads it. What that other assertion proves is "
                "not judged, except that `is not None`, `isinstance`, `not in`, `not items` and another `all(...)` "
                "prove nothing. The result of a call that gets `items` counts as computed from it. With an `if` clause nothing counts as proof, because the filter can drop every element."
            ),
            (
                "For `parameterized.expand` imported at module level with an inline list or tuple passed positionally or as "
                "`input=`, a filtered `all(...)` still gets a warning. With at least two explicit rows, the rule "
                "replaces a proposed set comparison with advice to check each case's expected matches, because "
                "some cases may have none. Starred rows do not count. Ambiguous or mutated imports keep the usual advice."
            ),
            (
                "Elements that a fixture or a helper always provides are not recognised; the set comparison is still "
                "the stronger check there. Assertions in helpers, nested functions and fixtures, and in tests or classes with a "
                "`parametrize` or `given` decorator, are not read, because an empty result can be right for some of the "
                "inputs. An alias of such a decorator is not recognised."
            ),
            (
                "The edit is a suggestion: the values may not be hashable, and a test that was empty all along fails "
                "after it. It is withheld next to comments, for an expected value that is not a constant, name, "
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
            or "all" not in context.symbol_source
            or not context.path.stem.startswith("test_")
        ):
            return []
        found = list(_unproven_claims(context.tree))
        if not found:
            return []
        comments = comment_line_numbers(context.source)
        return [self._diagnostic(context, claim, comments) for claim in found]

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
    if not context.module_imports.resolves(owner, sources=_PARAMETERIZED, symbol="parameterized"):
        return False
    name = root_name(owner)
    scope = context.parents[function]
    inventory = context.binding_inventory
    class_bindings = inventory.bindings.get(scope, {}) if isinstance(scope, ast.ClassDef) else ()
    if (
        inventory.wildcard
        or name is None
        or name in inventory.mutated
        or name in inventory.external_bindings
        or name in class_bindings
    ):
        return False
    match inventory.bindings.get(context.tree, {}).get(name):
        case [ast.alias() as binding]:
            return context.parents[context.parents[binding]] is context.tree
        case _:
            return False


def _unproven_claims(tree: ast.Module) -> Iterator[_Claim]:
    for function in _test_functions(tree):
        claims = () if _runs_for_many_inputs(function) else tuple(_claims(function))
        if claims:
            evidence = _Evidence(function)
            yield from (claim for claim in claims if not evidence.proves_elements(claim.generator.generators[0]))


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
            case _:
                pass


def _names(expression: ast.expr) -> frozenset[str]:
    return frozenset(node.id for node in walk_ast(expression) if isinstance(node, ast.Name))


@final
class _Evidence:
    def __init__(self, function: _Function) -> None:
        self._values: defaultdict[str, list[ast.expr]] = defaultdict(list)
        for node in walk_ast(function):
            match node:
                case (
                    ast.Assign(targets=[ast.Name(id=name)], value=value)
                    | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                    | ast.NamedExpr(target=ast.Name(id=name), value=value)
                ):
                    self._values[name].append(value)
                case _:
                    pass

        self._read = self._with_sources(set(_read_expressions(function)))

    def _with_sources(self, read: set[str]) -> frozenset[str]:
        unread = {ast.dump(ast.Name(name, ast.Load())): values for name, values in self._values.items()}
        while computed := read & unread.keys():
            for name in computed:
                read.update(_parts(*unread.pop(name)))
        return frozenset(read)

    def proves_elements(self, clause: ast.comprehension) -> bool:
        return not clause.ifs and self._has_elements(clause.iter, frozenset())

    def _has_elements(self, items: ast.expr, seen: frozenset[str]) -> bool:
        if ast.dump(items) in self._read:
            return True
        match items:
            case ast.Name(id=name):
                return self._name_has_elements(name, seen)
            case ast.Attribute(attr=name):
                return _is_constant_or_class(name)
            case ast.Constant(value=str(text)):
                return bool(text)
            case ast.Tuple(elts=elements) | ast.List(elts=elements) | ast.Set(elts=elements):
                return self._any_element(elements, seen)
            case ast.Dict(keys=keys):
                return any(key is not None for key in keys)
            case (
                ast.ListComp(generators=clauses)
                | ast.SetComp(generators=clauses)
                | ast.GeneratorExp(generators=clauses)
                | ast.DictComp(generators=clauses)
            ):
                return all(not clause.ifs and self._has_elements(clause.iter, seen) for clause in clauses)
            case ast.Subscript(value=value, slice=ast.Slice()):
                return ast.dump(value) in self._read
            case ast.BinOp(left=left, op=ast.Mult(), right=ast.Constant()):
                return self._has_elements(left, seen)
            case ast.Await(value=value):
                return self._has_elements(value, seen)
            case ast.Call():
                return self._call_has_elements(items, seen)
            case _:
                return False

    def _name_has_elements(self, name: str, seen: frozenset[str]) -> bool:
        if _is_constant_or_class(name):
            return True
        match self._values.get(name):
            case [value] if name not in seen:
                return self._has_elements(value, seen | {name})
            case _:
                return False

    def _call_has_elements(self, call: ast.Call, seen: frozenset[str]) -> bool:
        match call:
            case ast.Call(func=ast.Name(id="range"), args=arguments):
                return all(_is_known_number(argument) for argument in arguments)
            case ast.Call(func=ast.Name(id="zip"), args=[_, *_] as arguments):
                return all(self._has_elements(argument, seen) for argument in arguments)
            case ast.Call(func=ast.Name(id=name), args=[argument, *_]) if name in _SAME_ELEMENTS:
                return self._has_elements(argument, seen)
            case ast.Call(func=ast.Attribute(value=value, attr=name), args=[]) if name in _VIEWS:
                return self._has_elements(value, seen)
            case ast.Call(func=ast.Name(id="gather") | ast.Attribute(attr="gather"), args=arguments):
                return self._any_element(arguments, seen)
            case _:
                return False

    def _any_element(self, elements: Sequence[ast.expr], seen: frozenset[str]) -> bool:
        return any(
            not isinstance(element, ast.Starred) or self._has_elements(element.value, seen) for element in elements
        )


def _is_known_number(argument: ast.expr) -> bool:
    return isinstance(argument, ast.Constant) or (isinstance(argument, ast.Name) and _is_constant_or_class(argument.id))


def _is_constant_or_class(name: str) -> bool:
    return name.lstrip("_")[:1].isupper()


def _read_expressions(function: _Function) -> Iterator[str]:
    yield from _appended_names(function)
    for node in walk_ast(function):
        match node:
            case ast.Assert(test=test):
                yield from _parts(*_telling_conditions(test))
            case ast.If(test=test) | ast.IfExp(test=test):
                yield from _parts(test)
            case ast.Call(func=ast.Attribute(attr=name), args=arguments) if name in _EQUALITY_ASSERTS:
                yield from _parts(*arguments)
            case ast.Call(func=ast.Name(id="max" | "min" | "next"), args=[value]):
                yield from _parts(value)
            case ast.Subscript(value=value, slice=ast.Constant(value=int()) | ast.UnaryOp(), ctx=ast.Load()):
                yield ast.dump(value)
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


def _appended_names(node: ast.AST) -> Iterator[str]:
    for child in children(node):
        match child:
            case ast.For(iter=ast.Tuple() | ast.List() | ast.Call(func=ast.Name(id="range"))):
                yield from _appended_names(child)
            case (
                ast.FunctionDef()
                | ast.AsyncFunctionDef()
                | ast.ClassDef()
                | ast.Lambda()
                | ast.For()
                | ast.AsyncFor()
                | ast.While()
            ):
                pass
            case ast.Call(func=ast.Attribute(value=ast.Name() as owner, attr="append")):
                yield ast.dump(owner)
            case _:
                yield from _appended_names(child)


def _parts(*conditions: ast.expr) -> Iterator[str]:
    for condition in conditions:
        yield from (ast.dump(part) for part in walk_ast(condition) if isinstance(part, ast.expr))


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
