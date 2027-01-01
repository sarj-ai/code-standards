from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from itertools import pairwise
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
    is_suppressed,
)
from sarj_python_lint.rules._ast_index import children, walk as walk_ast
from sarj_python_lint.rules._ast_names import dotted_parts
from sarj_python_lint.rules._comments import comment_line_numbers
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Mapping, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._ast_index import NodeIndex
    from sarj_python_lint.rules._nonempty_guards import PresenceKind


_Callable = ast.FunctionDef | ast.AsyncFunctionDef
_Init = ast.Assign | ast.AnnAssign
_PROHIBITED_EXPRESSION_NODES = (
    ast.Await,
    ast.DictComp,
    ast.GeneratorExp,
    ast.Lambda,
    ast.ListComp,
    ast.NamedExpr,
    ast.SetComp,
    ast.Yield,
    ast.YieldFrom,
)
_MAX_REPLACEMENT_WIDTH = 120
_MIN_ORDERED_FILTERS = 2
_COUNT_BUILTINS = frozenset({"len", "sum"})


class _CollectionKind(StrEnum):
    DICT = "dict"
    LIST = "list"
    SET = "set"


@dataclass(frozen=True)
class _InitializedCollection:
    name: str
    kind: _CollectionKind


@dataclass(frozen=True)
class _Candidate:
    kind: _CollectionKind
    name: str
    action: str = "populates"


@dataclass(frozen=True)
class _LoopReplacement:
    kind: _CollectionKind
    expression: str
    action: str = "populates"
    allow_multiline: bool = False


@dataclass(frozen=True)
class _OwnerBindings:
    names: Mapping[str, list[ast.Name | ast.arg]]
    external: frozenset[str]
    local_nodes: frozenset[int]
    captured: frozenset[str]
    observes_namespace: bool


@final
class PreferCollectionComprehension(Rule):
    id = "prefer-collection-comprehension"
    code = "SARJ430"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Single-purpose fresh collection builder loop — prefer a direct comprehension.",
        rationale=(
            "An empty collection followed by a loop whose only behavior is one projection or filtered insertion "
            "spreads a declarative map/filter across mutable scaffolding."
        ),
        remediation=(
            "Build the fresh collection with one dict, list, or set comprehension. When a list candidate must be "
            "computed once and reused in the element, bind it in the filter with :=. Keep the loop when mutation "
            "is incremental, evaluation order is observable, or the imperative form carries additional behavior."
        ),
        category=RuleCategory.STYLE,
        autofix=AutofixPolicy.SAFE,
        limitations=(
            "Safe fixes apply only error-level candidates in undecorated module functions with no parameters and exactly initialization, one loop over literal primitive elements or correctly unpacked literal pairs, and return. List/set elements and dictionary keys/values must be primitive literals, bound loop names, or tuples composed of them. Unknown iterators, callbacks, properties, overloads, reachable errors, extra statements and advisory candidates remain review-only; the initialized binding and annotation are retained. An unannotated collection in a function with a return annotation, and literals written with digit separators, another base or escapes, are left alone too.",
            "Supported list/set builders and dictionary builders with stable loop-local-name or literal keys block as errors. Dictionary attribute/descriptor keys remain advisory because assignment evaluates value before key while a comprehension evaluates key before value.",
            "Function-local fresh collection builders are checked. Lists may have non-observing assignment preparation before a single-purpose loop, ordered continue guards, and a constructor projection. Those additional shapes are review-only; preserve guard order and never move construction or scope automatically.",
            (
                "The rule fills gaps left by Ruff PERF401, PERF403, and FURB142: derived dict projections, "
                "constructor-valued and filtered dict projections, destructured list projections, narrowly filtered computed list candidates, and filtered set "
                "builders."
            ),
            (
                "Comments, loop-target leakage, try blocks, aliases, complex projections, and replacements that "
                "do not fit a 120-column line or a simple formatter-style multiline comprehension are excluded. "
                "Namespace observers, explicit inspect/sys frame access, and collections referenced by nested functions "
                "are excluded. Dynamic function aliases and helper-hidden frame reads are not resolved. "
                "Only the literal-domain subset is autofixed; other dictionary key/value evaluation order remains review-only."
            ),
            (
                "Attribute projections can invoke properties or descriptors, so reviewers should keep the loop "
                "when the relative order of those reads is observable."
            ),
            (
                "Computed list candidates are limited to one local assignment, separate or bound in the None test, a truthiness or None filter, and "
                "one bounded projection. Validation, logging, exceptions, multiple guards, and secondary mutation "
                "remain imperative."
            ),
            (
                "Imperative boolean-search loops (`found = False; for x in xs: if cond: found = True; break` and "
                "`for x in xs: if cond: return True; return False`, plus their `all(...)` duals), filtered counting "
                "loops (`count = 0; for x in xs: if cond: count += 1`), and first-match search loops "
                "(`found = None; for x in xs: if cond: found = expr; break`) are reported as warnings and remain "
                "review-only."
            ),
            (
                "In production function bodies, `len([item for item in items if condition])` also warns when "
                "the element is a loop variable and all clauses are synchronous. The first iterable can be a name, "
                "an attribute chain or a no-argument `.values()` call on either. Later iterables must be names. Use "
                "`sum(1 for item in items if condition)` to avoid retaining every match. Review object lifetimes "
                "and predicates that may raise StopIteration, which becomes RuntimeError inside a generator. "
                "Tests, assertions and uncertain builtin bindings are excluded. No automatic fix applies."
            ),
        ),
        examples={
            "prepared-ordered-filters": RuleExample(
                scenario="prepared-list",
                title="Preparation and ordered continue guards still build one fresh list",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/records.py": "def records(rows):\n    result = []\n    allowed = {'ready'}\n    for row in rows:\n        if row.kind not in allowed:\n            continue\n        if row.hidden:\n            continue\n        result.append(Record(row.value))\n    return result\n"
                },
                focus_path="app/records.py",
                expected_count=1,
                public=True,
            ),
            "prepared-list-escapes": RuleExample(
                scenario="prepared-list",
                title="An observed list must retain its incremental construction",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/records.py": "def records(rows):\n    result = []\n    observed = register(result)\n    for row in rows:\n        if row.hidden:\n            continue\n        if row.deleted:\n            continue\n        result.append(Record(row.value))\n    return result\n"
                },
                focus_path="app/records.py",
                expected_count=0,
                public=True,
            ),
            "constructor-dict-projection-loop": RuleExample(
                title="Build constructor-valued dictionaries directly",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/views.py": "def views(rows, labels):\n"
                    "    result = {}\n"
                    "    for key, row in rows:\n"
                    "        result[key] = EntryView(id=key, label=labels.get(key))\n"
                    "    return result\n"
                },
                focus_path="app/views.py",
                expected_count=1,
                public=True,
                scenario="constructor-dict",
            ),
            "constructor-dict-comprehension": RuleExample(
                title="Keep constructor-valued dictionaries declarative",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/views.py": "def views(rows, labels):\n"
                    "    return {key: EntryView(id=key, label=labels.get(key)) for key, row in rows}\n"
                },
                focus_path="app/views.py",
                expected_count=0,
                public=True,
                scenario="constructor-dict",
            ),
            "derived-dict-projection-loop": RuleExample(
                title="Build a projected dictionary directly",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/capacity.py": "def organization_caps(rows):\n"
                    "    caps: dict[str, int] = {}\n"
                    "    for key, row in rows:\n"
                    "        caps[key] = row.organization_cap\n"
                    "    return caps\n"
                },
                focus_path="app/capacity.py",
                expected_count=1,
                public=True,
            ),
            "computed-filtered-list-loop": RuleExample(
                title="Compute and filter a list candidate directly",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/intervals.py": "def clipped(items, bounds):\n"
                    "    result: list[Interval] = []\n"
                    "    for item in items:\n"
                    "        value = item.clipped(bounds)\n"
                    "        if value is not None:\n"
                    "            result.append(value)\n"
                    "    return result\n"
                },
                focus_path="app/intervals.py",
                expected_count=1,
                public=True,
                scenario="computed-filter",
            ),
            "computed-filtered-list-comprehension": RuleExample(
                title="Keep a computed filtered list declarative",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/intervals.py": "def clipped(items, bounds):\n"
                    "    return [\n"
                    "        value\n"
                    "        for item in items\n"
                    "        if (value := item.clipped(bounds)) is not None\n"
                    "    ]\n"
                },
                focus_path="app/intervals.py",
                expected_count=0,
                public=True,
                scenario="computed-filter",
            ),
            "direct-dict-comprehension": RuleExample(
                title="Keep the collection projection declarative",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/capacity.py": "def organization_caps(rows):\n    return {key: row.organization_cap for key, row in rows}\n"
                },
                focus_path="app/capacity.py",
                expected_count=0,
                public=True,
            ),
            "safe-autofix-subset": RuleExample(
                title="A proven subset has a convergent automatic fix",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/service.py": "def values():\n    result = {}\n    for key, row in [('a', 1), ('b', 2), ('a', 3)]:\n        result[key] = (row,)\n    return result\n"
                },
                fixed_files={
                    "app/service.py": "def values():\n    result = {key: (row,) for (key, row) in [('a', 1), ('b', 2), ('a', 3)]}\n    return result\n"
                },
                focus_path="app/service.py",
                expected_count=1,
            ),
            "boolean-flag-search-loop": RuleExample(
                scenario="boolean-search",
                title="A loop sets a boolean flag and breaks instead of using any()",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/checks.py": "def has_expired(items):\n    found = False\n    for item in items:\n        if item.expired:\n            found = True\n            break\n    return found\n"
                },
                focus_path="app/checks.py",
                expected_count=1,
                public=True,
            ),
            "boolean-any-expression": RuleExample(
                scenario="boolean-search",
                title="any() expresses the boolean search declaratively",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/checks.py": "def has_expired(items):\n    return any(item.expired for item in items)\n"},
                focus_path="app/checks.py",
                expected_count=0,
                public=True,
            ),
            "counting-accumulator-loop": RuleExample(
                scenario="counting-loop",
                title="A loop counts matching items imperatively instead of using sum()",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/metrics.py": "def count_active(items):\n    total = 0\n    for item in items:\n        if item.active:\n            total += 1\n    return total\n"
                },
                focus_path="app/metrics.py",
                expected_count=1,
                public=True,
            ),
            "counting-sum-expression": RuleExample(
                scenario="counting-loop",
                title="sum() expresses the filtered count declaratively",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/metrics.py": "def count_active(items):\n    return sum(1 for item in items if item.active)\n"
                },
                focus_path="app/metrics.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        path = context.path
        if context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []

        source_lines = context.source_lines
        comments = comment_line_numbers(context.source)
        diagnostics: list[Diagnostic] = []
        set_shadowed = _set_is_shadowed(tree, node_index=context.node_index)
        any_all_shadowed = _names_are_shadowed(tree, frozenset({"any", "all"}), node_index=context.node_index)
        sum_shadowed = _names_are_shadowed(tree, frozenset({"sum"}), node_index=context.node_index)
        next_shadowed = _names_are_shadowed(tree, frozenset({"next"}), node_index=context.node_index)
        namespace_observers = _namespace_observer_calls(context)
        for owner in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            for finding, loop in _owner_candidates(
                owner, source_lines, comments, namespace_observers, set_shadowed=set_shadowed
            ):
                diagnostics.append(
                    Diagnostic(
                        path=path,
                        line=loop.lineno,
                        col=loop.col_offset + 1,
                        code=self.code,
                        message=_message(finding),
                        severity=Severity.ERROR
                        if not context.dynamic_namespace and _preserves_dict_key_order(loop, finding.kind)
                        else Severity.WARNING,
                    )
                )
            diagnostics.extend(_prepared_list_findings(context, owner, comments, namespace_observers, diagnostics))
            diagnostics.extend(
                _boolean_search_findings(
                    context,
                    owner,
                    comments,
                    namespace_observers,
                    any_all_shadowed=any_all_shadowed,
                    existing=diagnostics,
                )
            )
            diagnostics.extend(
                _count_and_first_match_findings(
                    context,
                    owner,
                    comments,
                    namespace_observers,
                    sum_shadowed=sum_shadowed,
                    next_shadowed=next_shadowed,
                    existing=diagnostics,
                )
            )
        diagnostics.extend(_filtered_count_findings(context, namespace_observers))
        return sorted(diagnostics, key=lambda diagnostic: (diagnostic.line, diagnostic.col))


def _filtered_count_findings(context: PythonFileContext, namespace_observers: frozenset[int]) -> Iterator[Diagnostic]:
    if "len" not in context.symbol_source or is_test_path(context.path) or is_test_support_path(context.path):
        return
    checked_builtins = False
    for items in context.nodes(ast.ListComp):
        match context.parents.get(items):
            case ast.Call(func=ast.Name(id="len"), args=[_], keywords=[]) as call:
                pass
            case _:
                continue
        if not _filtered_identity(items, namespace_observers) or not _in_count_body(call, context):
            continue
        if not checked_builtins and not _stable_count_builtins(context):
            return
        checked_builtins = True
        if not context.suppressions.is_suppressed(call.lineno, "SARJ430"):
            yield Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                "SARJ430",
                "This count stores all matches in a temporary list — prefer `sum(1 for ... if ...)`.",
                severity=Severity.WARNING,
            )


def _stable_count_builtins(context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    return (
        not inventory.wildcard
        and not context.dynamic_namespace
        and _COUNT_BUILTINS.isdisjoint(context.type_parameter_names)
        and all(_COUNT_BUILTINS.isdisjoint(names) for names in inventory.bindings.values())
        and not any(
            node.attr in _COUNT_BUILTINS and isinstance(node.ctx, (ast.Store, ast.Del))
            for node in context.nodes(ast.Attribute)
        )
    )


def _filtered_identity(items: ast.ListComp, namespace_observers: frozenset[int]) -> bool:
    if not isinstance(items.elt, ast.Name) or not any(clause.ifs for clause in items.generators):
        return False
    targets: set[str] = set()
    for index, clause in enumerate(items.generators):
        if (
            clause.is_async
            or not isinstance(clause.target, ast.Name)
            or not _count_iterable(clause.iter, first=index == 0)
        ):
            return False
        targets.add(clause.target.id)
    return items.elt.id in targets and not any(
        isinstance(node, _PROHIBITED_EXPRESSION_NODES)
        or id(node) in namespace_observers
        or (isinstance(node, ast.Name) and node.id in {"next", "super"})
        or (isinstance(node, ast.Attribute) and node.attr in {"next", "__next__", "super"})
        for clause in items.generators
        for condition in clause.ifs
        for node in walk_ast(condition)
    )


def _count_iterable(node: ast.expr, *, first: bool) -> bool:
    if not first:
        return isinstance(node, ast.Name)
    match node:
        case ast.Call(func=ast.Attribute(value=source, attr="values"), args=[], keywords=[]):
            return dotted_parts(source) is not None
        case _:
            return dotted_parts(node) is not None


def _in_count_body(node: ast.AST, context: PythonFileContext) -> bool:
    while (parent := context.parents.get(node)) is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return isinstance(node, ast.stmt)
            case ast.Assert() | ast.Lambda() | ast.ClassDef() | ast.Try() | ast.TryStar() | ast.TypeAlias():
                return False
            case ast.AnnAssign(annotation=annotation) if node is annotation:
                return False
            case _:
                node = parent
    return False


def _boolean_search_findings(
    context: PythonFileContext,
    owner: _Callable,
    comments: frozenset[int],
    namespace_observers: frozenset[int],
    *,
    any_all_shadowed: bool,
    existing: Sequence[Diagnostic],
) -> Iterator[Diagnostic]:
    if any_all_shadowed:
        return
    occupied = {finding.line for finding in existing}
    bindings: _OwnerBindings | None = None
    for block in _statement_blocks(owner.body):
        for first, second in pairwise(block):
            candidate = _boolean_pair_candidate(first, second, occupied=occupied, context=context)
            if candidate is None:
                continue
            bindings = bindings or _owner_bindings(owner, namespace_observers)
            diagnostic = _evaluate_boolean_candidate(candidate, bindings=bindings, comments=comments, context=context)
            if diagnostic is not None:
                occupied.add(diagnostic.line)
                yield diagnostic


@dataclass(frozen=True, slots=True)
class _FlagSearchMatch:
    init_stmt: _Init
    loop: ast.For
    flag_name: str
    init_value: bool
    test: ast.expr


@dataclass(frozen=True, slots=True)
class _ReturnSearchMatch:
    loop: ast.For
    ret_stmt: ast.Return
    inside_value: bool
    test: ast.expr


def _boolean_pair_candidate(
    first: ast.stmt, second: ast.stmt, *, occupied: AbstractSet[int], context: PythonFileContext
) -> _FlagSearchMatch | _ReturnSearchMatch | None:
    if (flag_match := _flag_break_match(first, second)) is not None:
        return (
            None
            if flag_match.loop.lineno in occupied
            or context.suppressions.is_suppressed(flag_match.loop.lineno, "SARJ430")
            else flag_match
        )
    if (return_match := _return_bool_match(first, second)) is not None:
        return (
            None
            if return_match.loop.lineno in occupied
            or context.suppressions.is_suppressed(return_match.loop.lineno, "SARJ430")
            else return_match
        )
    return None


def _evaluate_boolean_candidate(
    candidate: _FlagSearchMatch | _ReturnSearchMatch,
    *,
    bindings: _OwnerBindings,
    comments: frozenset[int],
    context: PythonFileContext,
) -> Diagnostic | None:
    if isinstance(candidate, _FlagSearchMatch):
        if not _valid_boolean_flag_loop(
            candidate.init_stmt,
            candidate.loop,
            candidate.flag_name,
            candidate.test,
            bindings=bindings,
            comments=comments,
        ):
            return None
        return Diagnostic(
            context.path,
            candidate.loop.lineno,
            candidate.loop.col_offset + 1,
            "SARJ430",
            _boolean_flag_message(candidate.flag_name, is_any=not candidate.init_value),
            severity=Severity.WARNING,
        )
    if not _valid_boolean_return_loop(candidate.loop, candidate.ret_stmt, candidate.test, bindings, comments):
        return None
    return Diagnostic(
        context.path,
        candidate.loop.lineno,
        candidate.loop.col_offset + 1,
        "SARJ430",
        _boolean_return_message(is_any=candidate.inside_value),
        severity=Severity.WARNING,
    )


def _flag_break_match(first: ast.stmt, second: ast.stmt) -> _FlagSearchMatch | None:
    if not isinstance(first, _Init) or not isinstance(second, ast.For) or second.orelse:
        return None
    match first:
        case (
            ast.Assign(targets=[ast.Name(id=flag_name)], value=ast.Constant(value=init_value))
            | ast.AnnAssign(target=ast.Name(id=flag_name), value=ast.Constant(value=init_value), simple=1)
        ) if type(init_value) is bool:
            pass
        case _:
            return None
    match second.body:
        case [
            ast.If(
                test=test,
                body=[
                    ast.Assign(targets=[ast.Name(id=updated)], value=ast.Constant(value=new_value)),
                    ast.Break(),
                ],
                orelse=[],
            )
        ] if updated == flag_name and type(new_value) is bool and new_value is not init_value:
            return _FlagSearchMatch(first, second, flag_name, init_value, test)
        case _:
            return None


def _return_bool_match(first: ast.stmt, second: ast.stmt) -> _ReturnSearchMatch | None:
    if not isinstance(first, ast.For) or first.orelse:
        return None
    if (
        not isinstance(second, ast.Return)
        or not isinstance(second.value, ast.Constant)
        or type(second.value.value) is not bool
    ):
        return None
    after_value = second.value.value
    match first.body:
        case [
            ast.If(
                test=test,
                body=[ast.Return(value=ast.Constant(value=inside_value))],
                orelse=[],
            )
        ] if type(inside_value) is bool and inside_value is not after_value:
            return _ReturnSearchMatch(first, second, inside_value, test)
        case _:
            return None


def _valid_boolean_flag_loop(
    init_stmt: _Init,
    loop: ast.For,
    flag_name: str,
    test: ast.expr,
    *,
    bindings: _OwnerBindings,
    comments: frozenset[int],
) -> bool:
    if bindings.observes_namespace or flag_name in bindings.captured | bindings.external:
        return False
    bound_names = _bound_names(loop.target)
    if not bound_names or _contains_starred(loop.target) or flag_name in bound_names:
        return False
    if _target_binding_is_observable(bindings, bound_names, loop) or _has_comment(init_stmt, loop, comments):
        return False
    return not (
        _loads_name(loop.iter, flag_name)
        or _loads_name(test, flag_name)
        or _contains_prohibited_expression(loop.iter)
        or _contains_prohibited_expression(test)
    )


def _valid_boolean_return_loop(
    loop: ast.For,
    ret_stmt: ast.Return,
    test: ast.expr,
    bindings: _OwnerBindings,
    comments: frozenset[int],
) -> bool:
    if bindings.observes_namespace:
        return False
    bound_names = _bound_names(loop.target)
    if not bound_names or _contains_starred(loop.target):
        return False
    if _target_binding_is_observable(bindings, bound_names, loop):
        return False
    end_line = ret_stmt.end_lineno or ret_stmt.lineno
    if any(loop.lineno <= line <= end_line for line in comments):
        return False
    return not _contains_prohibited_expression(loop.iter) and not _contains_prohibited_expression(test)


def _boolean_flag_message(name: str, *, is_any: bool) -> str:
    if is_any:
        return f"This loop only searches for a match to set boolean flag {name!r} — prefer `{name} = any(...)`."
    return (
        f"This loop only checks every item to set boolean flag {name!r} — prefer `{name} = all(...)` "
        "(or `not any(...)`)."
    )


def _boolean_return_message(*, is_any: bool) -> str:
    if is_any:
        return "This loop only searches for a match to return a boolean — prefer `return any(...)`."
    return "This loop only checks every item to return a boolean — prefer `return all(...)` (or `return not any(...)`)."


@dataclass(frozen=True, slots=True)
class _CountLoopMatch:
    init_stmt: _Init
    loop: ast.For
    counter_name: str
    test: ast.expr


@dataclass(frozen=True, slots=True)
class _FirstMatchLoop:
    init_stmt: _Init
    loop: ast.For
    result_name: str
    test: ast.expr
    value: ast.expr


def _count_and_first_match_findings(
    context: PythonFileContext,
    owner: _Callable,
    comments: frozenset[int],
    namespace_observers: frozenset[int],
    *,
    sum_shadowed: bool,
    next_shadowed: bool,
    existing: Sequence[Diagnostic],
) -> Iterator[Diagnostic]:
    if sum_shadowed and next_shadowed:
        return
    occupied = {finding.line for finding in existing}
    bindings: _OwnerBindings | None = None
    for block in _statement_blocks(owner.body):
        for first, second in pairwise(block):
            candidate = _accumulator_pair_candidate(
                first,
                second,
                occupied=occupied,
                sum_shadowed=sum_shadowed,
                next_shadowed=next_shadowed,
                context=context,
            )
            if candidate is None:
                continue
            bindings = bindings or _owner_bindings(owner, namespace_observers)
            diagnostic = _evaluate_accumulator_candidate(
                candidate, bindings=bindings, comments=comments, context=context
            )
            if diagnostic is not None:
                occupied.add(diagnostic.line)
                yield diagnostic


def _accumulator_pair_candidate(
    first: ast.stmt,
    second: ast.stmt,
    *,
    occupied: AbstractSet[int],
    sum_shadowed: bool,
    next_shadowed: bool,
    context: PythonFileContext,
) -> _CountLoopMatch | _FirstMatchLoop | None:
    if not sum_shadowed and (count_match := _count_loop_match(first, second)) is not None:
        return (
            None
            if count_match.loop.lineno in occupied
            or context.suppressions.is_suppressed(count_match.loop.lineno, "SARJ430")
            else count_match
        )
    if not next_shadowed and (first_match := _first_match_loop(first, second)) is not None:
        return (
            None
            if first_match.loop.lineno in occupied
            or context.suppressions.is_suppressed(first_match.loop.lineno, "SARJ430")
            else first_match
        )
    return None


def _evaluate_accumulator_candidate(
    candidate: _CountLoopMatch | _FirstMatchLoop,
    *,
    bindings: _OwnerBindings,
    comments: frozenset[int],
    context: PythonFileContext,
) -> Diagnostic | None:
    if isinstance(candidate, _CountLoopMatch):
        if not _valid_boolean_flag_loop(
            candidate.init_stmt,
            candidate.loop,
            candidate.counter_name,
            candidate.test,
            bindings=bindings,
            comments=comments,
        ):
            return None
        return Diagnostic(
            context.path,
            candidate.loop.lineno,
            candidate.loop.col_offset + 1,
            "SARJ430",
            f"This loop only counts matching items into {candidate.counter_name!r} — prefer `{candidate.counter_name} = sum(1 for ... if ...)`.",
            severity=Severity.WARNING,
        )
    if (
        not _valid_boolean_flag_loop(
            candidate.init_stmt,
            candidate.loop,
            candidate.result_name,
            candidate.test,
            bindings=bindings,
            comments=comments,
        )
        or _loads_name(candidate.value, candidate.result_name)
        or _contains_prohibited_expression(candidate.value)
    ):
        return None
    return Diagnostic(
        context.path,
        candidate.loop.lineno,
        candidate.loop.col_offset + 1,
        "SARJ430",
        f"This loop only searches for the first match to set {candidate.result_name!r} — prefer `{candidate.result_name} = next((... for ... if ...), None)`.",
        severity=Severity.WARNING,
    )


def _count_loop_match(first: ast.stmt, second: ast.stmt) -> _CountLoopMatch | None:
    if not isinstance(first, _Init) or not isinstance(second, ast.For) or second.orelse:
        return None
    match first:
        case (
            ast.Assign(targets=[ast.Name(id=counter_name)], value=ast.Constant(value=init_value))
            | ast.AnnAssign(target=ast.Name(id=counter_name), value=ast.Constant(value=init_value), simple=1)
        ) if type(init_value) is int and init_value == 0:
            pass
        case _:
            return None
    match second.body:
        case [ast.If(test=test, body=[increment], orelse=[])] if _increments_by_one(increment, counter_name):
            return _CountLoopMatch(first, second, counter_name, test)
        case [ast.If(test=test, body=[ast.Continue()], orelse=[]), increment] if _increments_by_one(
            increment, counter_name
        ):
            return _CountLoopMatch(first, second, counter_name, test)
        case _:
            return None


def _increments_by_one(statement: ast.stmt, name: str) -> bool:
    match statement:
        case ast.AugAssign(target=ast.Name(id=target), op=ast.Add(), value=ast.Constant(value=step)) if (
            target == name and type(step) is int and step == 1
        ):
            return True
        case ast.Assign(
            targets=[ast.Name(id=target)],
            value=ast.BinOp(left=left, op=ast.Add(), right=right),
        ) if target == name:
            return _is_name_plus_one(left, right, name) or _is_name_plus_one(right, left, name)
        case _:
            return False


def _is_name_plus_one(left: ast.expr, right: ast.expr, name: str) -> bool:
    return (
        isinstance(left, ast.Name)
        and left.id == name
        and isinstance(right, ast.Constant)
        and type(right.value) is int
        and right.value == 1
    )


def _first_match_loop(first: ast.stmt, second: ast.stmt) -> _FirstMatchLoop | None:
    if not isinstance(first, _Init) or not isinstance(second, ast.For) or second.orelse:
        return None
    match first:
        case (
            ast.Assign(targets=[ast.Name(id=result_name)], value=ast.Constant(value=None))
            | ast.AnnAssign(target=ast.Name(id=result_name), value=ast.Constant(value=None), simple=1)
        ):
            pass
        case _:
            return None
    match second.body:
        case [
            ast.If(
                test=test,
                body=[
                    ast.Assign(targets=[ast.Name(id=updated)], value=value),
                    ast.Break(),
                ],
                orelse=[],
            )
        ] if updated == result_name and not (isinstance(value, ast.Constant) and value.value is None):
            return _FirstMatchLoop(first, second, result_name, test, value)
        case _:
            return None


def _prepared_list_findings(
    context: PythonFileContext,
    owner: _Callable,
    comments: frozenset[int],
    namespace_observers: frozenset[int],
    existing: Sequence[Diagnostic],
) -> Iterator[Diagnostic]:
    occupied = {finding.line for finding in existing}
    for finding, loop in _prepared_list_candidates(owner, comments, namespace_observers):
        if loop.lineno in occupied or context.suppressions.is_suppressed(loop.lineno, "SARJ430"):
            continue
        yield Diagnostic(
            context.path,
            loop.lineno,
            loop.col_offset + 1,
            "SARJ430",
            f"Build fresh list '{finding.name}' with a comprehension; preserve ordered filters and preparation. This shape requires manual review.",
            severity=Severity.ERROR if not context.dynamic_namespace else Severity.WARNING,
        )


def _prepared_list_candidates(
    owner: _Callable, comments: frozenset[int], namespace_observers: frozenset[int]
) -> Iterator[tuple[_Candidate, ast.For]]:
    bindings = None
    for block in _statement_blocks(owner.body):
        for index, init in enumerate(block):
            if (
                not isinstance(init, _Init)
                or (initialized := _initialized_collection(init)) is None
                or initialized.kind is not _CollectionKind.LIST
            ):
                continue
            loop = _prepared_loop(block, index, initialized.name)
            if loop is None:
                continue
            bindings = bindings or _owner_bindings(owner, namespace_observers)
            if bindings.observes_namespace:
                return
            if _prepared_list_builder(
                initialized, init, loop, bindings, comments, prepared=block[index + 1] is not loop
            ):
                yield _Candidate(_CollectionKind.LIST, initialized.name), loop


def _prepared_loop(block: Sequence[ast.stmt], index: int, name: str) -> ast.For | None:
    for statement in block[index + 1 :]:
        match statement:
            case ast.Assign() | ast.AnnAssign():
                if any(isinstance(node, ast.Name) and node.id == name for node in walk_ast(statement)):
                    return None
            case ast.For(orelse=[]):
                return statement
            case _:
                return None
    return None


def _prepared_list_builder(
    initialized: _InitializedCollection,
    init: _Init,
    loop: ast.For,
    bindings: _OwnerBindings,
    comments: frozenset[int],
    *,
    prepared: bool,
) -> bool:
    name = initialized.name
    names = _bound_names(loop.target)
    if name in bindings.captured | bindings.external:
        return False
    if not names or name in names or _contains_starred(loop.target):
        return False
    if _target_binding_is_observable(bindings, names, loop) or _has_comment(init, loop, comments):
        return False
    if _loads_name(loop.iter, name) or _contains_prohibited_expression(loop.iter):
        return False
    guards = _continue_filters(loop.body)
    if len(guards) < _MIN_ORDERED_FILTERS and not prepared:
        return False
    remaining = loop.body[len(guards) :]
    expression = _single_method_argument(remaining[0], name, "append") if len(remaining) == 1 else None
    return (
        expression is not None
        and _bounded_list_projection(expression, names)
        and not any(_loads_name(node, name) for node in [expression, *guards])
        and not any(
            isinstance(part, ast.NamedExpr | ast.Await | ast.Yield | ast.YieldFrom | ast.Lambda)
            for guard in guards
            for part in walk_ast(guard)
        )
    )


def _continue_filters(body: Sequence[ast.stmt]) -> list[ast.expr]:
    guards: list[ast.expr] = []
    for statement in body:
        match statement:
            case ast.If(test=test, body=[ast.Continue()], orelse=[]):
                guards.append(test)
            case _:
                break
    return guards


def autofix_comprehension_replacement(
    context: PythonFileContext, owner: _Callable, init: _Init, loop: ast.For
) -> str | None:
    initialized = _initialized_collection(init)
    if initialized is None or context.dynamic_namespace:
        return None
    bindings = _owner_bindings(owner, _namespace_observer_calls(context))
    candidate = _candidate(
        bindings,
        init=init,
        loop=loop,
        source_lines=context.source_lines,
        comments=comment_line_numbers(context.source),
        set_shadowed=_set_is_shadowed(context.tree, node_index=context.node_index)
        if context.tree is not None
        else True,
    )
    if candidate is None or not _preserves_dict_key_order(loop, candidate.kind):
        return None
    replacement = _loop_replacement(loop, initialized.name, initialized.kind, _bound_names(loop.target), bindings)
    return None if replacement is None else replacement.expression


def _preserves_dict_key_order(loop: ast.For, kind: _CollectionKind) -> bool:
    if kind is not _CollectionKind.DICT:
        return True
    filtered = _filtered_statement_parts(loop.body)
    statement = filtered[0] if filtered is not None else loop.body[0]
    if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
        return False
    target = statement.targets[0]
    if not isinstance(target, ast.Subscript):
        return False
    return literal_collection_element(target.slice, _bound_names(loop.target))


def literal_collection_element(element: ast.expr, names: frozenset[str]) -> bool:
    if isinstance(element, ast.Tuple):
        return all(literal_collection_element(item, names) for item in element.elts)
    return isinstance(element, ast.Constant) or (isinstance(element, ast.Name) and element.id in names)


def _owner_candidates(
    owner: _Callable,
    source_lines: Sequence[str],
    comments: frozenset[int],
    namespace_observers: frozenset[int],
    *,
    set_shadowed: bool,
) -> Iterator[tuple[_Candidate, ast.For]]:
    bindings = None
    for block in _statement_blocks(owner.body):
        for init, loop in pairwise(block):
            if not isinstance(init, _Init) or not isinstance(loop, ast.For) or _initialized_collection(init) is None:
                continue
            if bindings is None:
                bindings = _owner_bindings(owner, namespace_observers)
            finding = _candidate(
                bindings,
                init=init,
                loop=loop,
                source_lines=source_lines,
                comments=comments,
                set_shadowed=set_shadowed,
            )
            if finding is not None:
                yield finding, loop


def _statement_blocks(body: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    yield body
    for statement in body:
        match statement:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.Try() | ast.TryStar():
                continue
            case ast.If() | ast.For() | ast.While():
                yield from _statement_blocks(statement.body)
                yield from _statement_blocks(statement.orelse)
            case ast.With() | ast.AsyncWith():
                continue
            case ast.Match(cases=cases):
                for case in cases:
                    yield from _statement_blocks(case.body)
            case _:
                continue


def _candidate(
    bindings: _OwnerBindings,
    *,
    init: ast.stmt,
    loop: ast.stmt,
    source_lines: Sequence[str],
    comments: frozenset[int],
    set_shadowed: bool,
) -> _Candidate | None:
    if not isinstance(init, _Init) or not isinstance(loop, ast.For) or loop.orelse:
        return None
    initialized = _initialized_collection(init)
    if initialized is None:
        return None
    name = initialized.name
    if bindings.observes_namespace or name in bindings.captured:
        return None
    if initialized.kind is _CollectionKind.SET and set_shadowed:
        return None
    if _has_comment(init, loop, comments) or is_suppressed(
        source_lines, loop.lineno, PreferCollectionComprehension.code
    ):
        return None
    bound_names = _bound_names(loop.target)
    if not bound_names or _contains_starred(loop.target) or name in bound_names:
        return None
    if _target_binding_is_observable(bindings, bound_names, loop):
        return None
    if _loads_name(loop.iter, name) or _contains_prohibited_expression(loop.iter) or name in bindings.external:
        return None

    try:
        replacement = _loop_replacement(loop, name, initialized.kind, bound_names, bindings)
        fits = replacement is not None and _replacement_fits(
            init, name, replacement.expression, allow_multiline=replacement.allow_multiline
        )
    except RecursionError, SyntaxError:
        return None
    if replacement is None or not fits:
        return None
    return _Candidate(kind=replacement.kind, name=name, action=replacement.action)


def _initialized_collection(statement: _Init) -> _InitializedCollection | None:
    match statement:
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Dict(keys=[], values=[])):
            return _InitializedCollection(name, _CollectionKind.DICT)
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.List(elts=[])):
            return _InitializedCollection(name, _CollectionKind.LIST)
        case ast.Assign(targets=[ast.Name(id=name)], value=ast.Call(func=ast.Name(id="set"), args=[], keywords=[])):
            return _InitializedCollection(name, _CollectionKind.SET)
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.Dict(keys=[], values=[]), simple=1):
            return _InitializedCollection(name, _CollectionKind.DICT)
        case ast.AnnAssign(target=ast.Name(id=name), value=ast.List(elts=[]), simple=1):
            return _InitializedCollection(name, _CollectionKind.LIST)
        case ast.AnnAssign(
            target=ast.Name(id=name),
            value=ast.Call(func=ast.Name(id="set"), args=[], keywords=[]),
            simple=1,
        ):
            return _InitializedCollection(name, _CollectionKind.SET)
        case _:
            return None


def _loop_replacement(
    loop: ast.For,
    name: str,
    initialized_kind: _CollectionKind,
    bound_names: frozenset[str],
    bindings: _OwnerBindings,
) -> _LoopReplacement | None:
    if initialized_kind is _CollectionKind.DICT:
        return _dict_replacement(loop, name, bound_names)
    if (
        initialized_kind is _CollectionKind.LIST
        and (replacement := _list_replacement(loop, name, bound_names, bindings)) is not None
    ):
        return replacement
    if initialized_kind is _CollectionKind.SET:
        return _set_replacement(loop, name, bound_names)
    return None


def _dict_replacement(loop: ast.For, name: str, bound_names: frozenset[str]) -> _LoopReplacement | None:
    condition = ""
    filtered = _filtered_statement_parts(loop.body)
    if filtered is not None:
        statement, test, inverted = filtered
        if _loads_name(test, name) or _contains_prohibited_expression(test):
            return None
        condition = f" if {_condition_source(test, inverted=inverted)}"
    elif len(loop.body) == 1:
        statement = loop.body[0]
    else:
        return None
    match statement:
        case ast.Assign(targets=[ast.Subscript(value=ast.Name(id=target), slice=key)], value=value) if target == name:
            pass
        case _:
            return None
    if not _valid_dict_projection(key, value, name, bound_names):
        return None
    return _LoopReplacement(
        _CollectionKind.DICT,
        f"{{{ast.unparse(key)}: {ast.unparse(value)} for {ast.unparse(loop.target)} "
        f"in {_comprehension_expression_source(loop.iter)}{condition}}}",
        "filters and populates" if filtered is not None else "populates",
        allow_multiline=isinstance(value, ast.Call),
    )


def _list_replacement(
    loop: ast.For, name: str, bound_names: frozenset[str], bindings: _OwnerBindings
) -> _LoopReplacement | None:
    if len(bound_names) > 1 and len(loop.body) == 1:
        expression = _single_method_argument(loop.body[0], name, "append")
        if expression is not None and not _loads_name(expression, name) and _simple_projection(expression, bound_names):
            return _LoopReplacement(
                _CollectionKind.LIST,
                f"[{ast.unparse(expression)} for {ast.unparse(loop.target)} in {_comprehension_expression_source(loop.iter)}]",
            )

    filtered = _filtered_list_parts(loop.body, name)
    if filtered is not None and len(bound_names) > 1:
        expression, test, inverted = filtered
        if (
            not _loads_name(expression, name)
            and not _loads_name(test, name)
            and _simple_projection(expression, bound_names)
            and not _contains_prohibited_expression(test)
        ):
            condition = _condition_source(test, inverted=inverted)
            return _LoopReplacement(
                _CollectionKind.LIST,
                f"[{ast.unparse(expression)} for {ast.unparse(loop.target)} in {_comprehension_expression_source(loop.iter)} "
                f"if {condition}]",
                "filters and appends to",
                allow_multiline=True,
            )

    return _computed_list_replacement(loop, name, bound_names, bindings)


def _filtered_statement_parts(body: Sequence[ast.stmt]) -> tuple[ast.stmt, ast.expr, bool] | None:
    match body:
        case [ast.If(test=test, body=[statement], orelse=[])]:
            return statement, test, False
        case [ast.If(test=test, body=[ast.Continue()], orelse=[]), statement]:
            return statement, test, True
        case _:
            return None


def _filtered_list_parts(body: Sequence[ast.stmt], name: str) -> tuple[ast.expr, ast.expr, bool] | None:
    parts = _filtered_statement_parts(body)
    if parts is None:
        return None
    statement, test, inverted = parts
    expression = _single_method_argument(statement, name, "append")
    return (expression, test, inverted) if expression is not None else None


def _computed_list_replacement(
    loop: ast.For, name: str, bound_names: frozenset[str], bindings: _OwnerBindings
) -> _LoopReplacement | None:
    match loop.body:
        case [ast.Assign(targets=[ast.Name(id=candidate)], value=value), *tail]:
            filtered = _filtered_list_parts(tail, name)
        case [
            ast.If(
                test=ast.Compare(left=ast.NamedExpr(target=ast.Name(id=candidate), value=value))
                | ast.Compare(comparators=[ast.NamedExpr(target=ast.Name(id=candidate), value=value)])
            ),
            *_,
        ]:
            filtered = _filtered_list_parts(loop.body, name)
        case _:
            return None

    if candidate == name or candidate in bound_names:
        return None
    if _target_binding_is_observable(bindings, frozenset({candidate}), loop):
        return None
    if _loads_name(value, name) or _contains_prohibited_expression(value):
        return None

    if filtered is None:
        return None
    expression, test, inverted = filtered
    condition_kind = _computed_condition_kind(test, candidate, inverted=inverted)
    if condition_kind is None:
        return None
    if _loads_name(expression, name) or not _loads_name(expression, candidate):
        return None
    projection_names = bound_names | frozenset({candidate})
    if not _bounded_list_projection(expression, projection_names):
        return None

    assignment = f"({candidate} := {ast.unparse(value)})"
    condition = assignment if condition_kind == "truthy" else f"{assignment} is not None"
    return _LoopReplacement(
        _CollectionKind.LIST,
        f"[{ast.unparse(expression)} for {ast.unparse(loop.target)} in {_comprehension_expression_source(loop.iter)} if {condition}]",
        "computes, filters, and appends to",
        allow_multiline=True,
    )


def _computed_condition_kind(test: ast.expr, candidate: str, *, inverted: bool) -> PresenceKind | None:
    if not inverted and isinstance(test, ast.Name) and test.id == candidate:
        return "truthy"
    if (
        inverted
        and isinstance(test, ast.UnaryOp)
        and isinstance(test.op, ast.Not)
        and isinstance(test.operand, ast.Name)
        and test.operand.id == candidate
    ):
        return "truthy"
    match test:
        case (
            ast.Compare(
                left=ast.Name(id=left) | ast.NamedExpr(target=ast.Name(id=left)),
                ops=[operator],
                comparators=[ast.Constant(value=None)],
            )
            | ast.Compare(
                left=ast.Constant(value=None),
                ops=[operator],
                comparators=[ast.Name(id=left) | ast.NamedExpr(target=ast.Name(id=left))],
            )
        ) if left == candidate and (
            (not inverted and isinstance(operator, ast.IsNot)) or (inverted and isinstance(operator, ast.Is))
        ):
            return "not-none"
        case _:
            return None


def _bounded_list_projection(node: ast.expr, names: frozenset[str]) -> bool:
    if _simple_projection(node, names):
        return True
    match node:
        case ast.Call(func=func, args=args, keywords=keywords):
            if (
                any(isinstance(argument, ast.Starred) for argument in args)
                or any(keyword.arg is None for keyword in keywords)
                or not _dotted_name(func)
            ):
                return False
            values = (*args, *(keyword.value for keyword in keywords))
            return all(
                not any(isinstance(item, ast.Call) for item in walk_ast(value))
                and not _contains_prohibited_expression(value)
                for value in values
            )
        case _:
            return False


def _dotted_name(node: ast.expr) -> bool:
    match node:
        case ast.Name():
            return True
        case ast.Attribute(value=value):
            return _dotted_name(value)
        case _:
            return False


def _comprehension_expression_source(iterable: ast.expr) -> str:
    source = ast.unparse(iterable)
    return f"({source})" if isinstance(iterable, ast.IfExp) else source


def _condition_source(test: ast.expr, *, inverted: bool) -> str:
    if not inverted:
        return _comprehension_expression_source(test)
    return ast.unparse(ast.UnaryOp(op=ast.Not(), operand=test))


def _single_method_argument(statement: ast.stmt, name: str, method: str) -> ast.expr | None:
    match statement:
        case ast.Expr(
            value=ast.Call(
                func=ast.Attribute(value=ast.Name(id=receiver), attr=called),
                args=[argument],
                keywords=[],
            )
        ) if receiver == name and called == method:
            return argument
        case _:
            return None


def _simple_projection(node: ast.AST, bound_names: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name in bound_names
        case ast.Constant():
            return True
        case ast.Attribute(value=value):
            return _simple_projection(value, bound_names)
        case ast.Tuple() | ast.List():
            return bool(node.elts) and all(_simple_projection(element, bound_names) for element in node.elts)
        case _:
            return False


def _valid_dict_projection(key: ast.expr, value: ast.expr, name: str, bound_names: frozenset[str]) -> bool:
    if _loads_name(key, name) or _loads_name(value, name):
        return False
    return (
        _simple_projection(key, bound_names)
        and (_simple_projection(value, bound_names) or _constructor_projection(value))
        and (_is_derived(key) or _is_derived(value) or isinstance(value, ast.Call))
    )


def _constructor_projection(node: ast.expr) -> bool:
    if not isinstance(node, ast.Call) or _contains_prohibited_expression(node):
        return False
    return all(
        _dotted_name(call.func)
        and not any(isinstance(argument, ast.Starred) for argument in call.args)
        and all(keyword.arg is not None for keyword in call.keywords)
        for call in walk_ast(node)
        if isinstance(call, ast.Call)
    )


def _is_derived(node: ast.AST) -> bool:
    return isinstance(node, (ast.Attribute, ast.Tuple, ast.List))


def _bound_names(target: ast.expr) -> frozenset[str]:
    return frozenset(
        node.id for node in walk_ast(target) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
    )


def _contains_starred(target: ast.expr) -> bool:
    return any(isinstance(node, ast.Starred) for node in walk_ast(target))


def _loads_name(node: ast.AST, name: str) -> bool:
    return any(
        isinstance(item, ast.Name) and isinstance(item.ctx, ast.Load) and item.id == name for item in walk_ast(node)
    )


def _contains_prohibited_expression(node: ast.AST) -> bool:
    return any(isinstance(item, _PROHIBITED_EXPRESSION_NODES) for item in walk_ast(node))


def _owner_bindings(owner: _Callable, namespace_observers: frozenset[int]) -> _OwnerBindings:
    nodes = tuple(walk_ast(owner))
    names: defaultdict[str, list[ast.Name | ast.arg]] = defaultdict(list)
    for node in nodes:
        match node:
            case ast.Name():
                names[node.id].append(node)
            case ast.arg():
                names[node.arg].append(node)
            case _:
                pass
    return _OwnerBindings(
        names=dict(names),
        external=frozenset(
            name for node in nodes if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names
        ),
        local_nodes=frozenset(_comprehension_local_nodes(nodes, frozenset(names))),
        captured=_captured_names(owner),
        observes_namespace=any(id(node) in namespace_observers for node in nodes),
    )


def _namespace_observer_calls(context: PythonFileContext) -> frozenset[int]:
    observers = {
        "builtins": {"locals", "vars", "eval", "exec"},
        "inspect": {"currentframe", "stack", "trace", "getouterframes", "getinnerframes", "getargvalues"},
        "sys": {"_getframe"},
    }
    modules: defaultdict[str, set[str]] = defaultdict(set)
    symbols = observers["builtins"].copy()
    for node in context.nodes(ast.Import):
        for alias in node.names:
            if alias.name in observers:
                modules[alias.asname or alias.name].update(observers[alias.name])
    for node in context.nodes(ast.ImportFrom):
        symbols.update(_observer_import_symbols(node, observers))
    return frozenset(
        id(call) for call in context.nodes(ast.Call) if _is_namespace_observer(call.func, symbols, modules)
    )


def _observer_import_symbols(node: ast.ImportFrom, observers: dict[str, set[str]]) -> set[str]:
    if node.level or node.module not in observers:
        return set()
    if node.module == "inspect" and any(alias.name == "*" for alias in node.names):
        return observers["inspect"]
    return {alias.asname or alias.name for alias in node.names if alias.name in observers[node.module]}


def _is_namespace_observer(function: ast.expr, symbols: AbstractSet[str], modules: Mapping[str, set[str]]) -> bool:
    match function:
        case ast.Name(id=name):
            return name in symbols
        case ast.Attribute(value=ast.Name(id=module), attr=symbol):
            return module in modules and symbol in modules[module]
        case _:
            return False


def _captured_names(owner: _Callable) -> frozenset[str]:
    captured: set[str] = set()
    pending: list[tuple[ast.AST, bool]] = [(owner, False)]
    while pending:
        node, nested = pending.pop()
        nested = nested or (node is not owner and isinstance(node, (_Callable, ast.Lambda, ast.ClassDef)))
        if nested and isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            captured.add(node.id)
        pending.extend((child, nested) for child in children(node))
    return frozenset(captured)


def _target_binding_is_observable(bindings: _OwnerBindings, names: frozenset[str], loop: ast.For) -> bool:
    if not bindings.external.isdisjoint(names) or any(_loads_name(loop.iter, name) for name in names):
        return True
    end_line = loop.end_lineno or loop.lineno
    for name in names:
        for node in bindings.names.get(name, []):
            if isinstance(node, ast.arg):
                return True
            if id(node) in bindings.local_nodes:
                continue
            if node.lineno < loop.lineno or (node.lineno > end_line and isinstance(node.ctx, (ast.Load, ast.Del))):
                return True
    return False


def _comprehension_local_nodes(nodes: Iterable[ast.AST], names: frozenset[str]) -> set[int]:
    local_nodes: set[int] = set()
    for node in nodes:
        if not isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        bound = _bound_names(node.generators[0].target) & names
        if not bound:
            continue
        scoped: list[ast.AST] = [node.generators[0].target, *node.generators[0].ifs, *node.generators[1:]]
        scoped.extend((node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,))
        local_nodes.update(
            id(child)
            for expression in scoped
            for child in walk_ast(expression)
            if isinstance(child, ast.Name) and child.id in bound
        )
    return local_nodes


def _set_is_shadowed(tree: ast.Module, *, node_index: NodeIndex | None) -> bool:
    return _names_are_shadowed(tree, frozenset({"set"}), node_index=node_index)


def _names_are_shadowed(tree: ast.Module, targets: frozenset[str], *, node_index: NodeIndex | None) -> bool:
    for node in walk_ast(tree, index=node_index):
        match node:
            case ast.arg(arg=name) if name in targets:
                return True
            case ast.Name(id=name, ctx=ast.Store()) if name in targets:
                return True
            case (
                ast.ExceptHandler(name=name)
                | ast.MatchAs(name=name)
                | ast.MatchStar(name=name)
                | ast.MatchMapping(rest=name)
                | ast.FunctionDef(name=name)
                | ast.AsyncFunctionDef(name=name)
                | ast.ClassDef(name=name)
            ) if name in targets:
                return True
            case ast.Import(names=names) | ast.ImportFrom(names=names) if any(
                (alias.asname or alias.name) in targets for alias in names
            ):
                return True
            case _:
                continue
    return False


def _replacement_fits(init: _Init, name: str, expression: str, *, allow_multiline: bool) -> bool:
    comprehension = ast.parse(expression, mode="eval").body
    prefix = f"{name} = "
    if isinstance(init, ast.AnnAssign):
        prefix = f"{name}: {ast.unparse(init.annotation)} = "
    if init.col_offset + len(prefix) + len(expression) <= _MAX_REPLACEMENT_WIDTH:
        return True
    if not allow_multiline:
        return False
    if expression.startswith("{"):
        if not isinstance(comprehension, ast.DictComp) or not isinstance(comprehension.value, ast.Call):
            return False
        call = comprehension.value
        generator = comprehension.generators[0]
        lines = (
            f"{ast.unparse(comprehension.key)}: {ast.unparse(call.func)}(",
            *(f"    {ast.unparse(argument)}," for argument in call.args),
            *(f"    {keyword.arg}={ast.unparse(keyword.value)}," for keyword in call.keywords),
            f"for {ast.unparse(generator.target)} in {_comprehension_expression_source(generator.iter)}",
            *(f"if {_comprehension_expression_source(test)}" for test in generator.ifs),
        )
        return init.col_offset + len(prefix) + 1 <= _MAX_REPLACEMENT_WIDTH and all(
            init.col_offset + 4 + len(line) <= _MAX_REPLACEMENT_WIDTH for line in lines
        )
    if not (expression.startswith("[") and expression.endswith("]")):
        return False
    content = expression[1:-1]
    return (
        init.col_offset + len(prefix) + 1 <= _MAX_REPLACEMENT_WIDTH
        and init.col_offset + 4 + len(content) <= _MAX_REPLACEMENT_WIDTH
    )


def _has_comment(init: _Init, loop: ast.For, comments: frozenset[int]) -> bool:
    end_line = loop.end_lineno or loop.lineno
    return any(init.lineno <= line <= end_line for line in comments)


def _set_replacement(loop: ast.For, name: str, bound_names: frozenset[str]) -> _LoopReplacement | None:
    parts = _filtered_statement_parts(loop.body)
    if parts is None:
        return None
    statement, test, inverted = parts
    expression = _single_method_argument(statement, name, "add")
    if (
        expression is None
        or _loads_name(test, name)
        or _loads_name(expression, name)
        or not _simple_projection(expression, bound_names)
        or _contains_prohibited_expression(test)
    ):
        return None
    return _LoopReplacement(
        _CollectionKind.SET,
        f"{{{ast.unparse(expression)} for {ast.unparse(loop.target)} "
        f"in {_comprehension_expression_source(loop.iter)} if {_condition_source(test, inverted=inverted)}}}",
    )


def _message(finding: _Candidate) -> str:
    qualifier = "filtered " if finding.action != "populates" else ""
    return (
        f"This loop only {finding.action} fresh {finding.kind} {finding.name!r} — prefer a "
        f"{qualifier}{finding.kind} comprehension."
    )
