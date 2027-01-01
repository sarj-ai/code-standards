import ast
from collections.abc import Sequence
from dataclasses import dataclass
import re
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
from sarj_python_lint.rules._annotation_semantics import AnnotationSemantics, module_rebindings
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._ast_names import empty_literal_iterable as _empty, terminal_name, unqualified_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._sql import spliced_sql, template_parameters
from sarj_python_lint.rules._store_writes import depends_on_target, discarded_call, known_single_iteration, sql_query
from sarj_python_lint.rules._test_composition import direct_nodes
from sarj_python_lint.rules.no_psycopg_execution_outside_injected_owner import (
    execution_query,
    psycopg_execution_calls,
)


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_BAD = "from psycopg import AsyncConnection\nasync def remove(connection: AsyncConnection, rows):\n    for row in rows:\n        await connection.execute('DELETE FROM item WHERE id = %s', (row.id,))\n"
_GOOD = "from psycopg import AsyncConnection\nasync def remove(connection: AsyncConnection, rows):\n    identifiers = [row.id for row in rows]\n    await connection.execute('DELETE FROM item WHERE id = ANY(%s)', (identifiers,))\n"
_EXECUTEMANY_BAD = "from psycopg import AsyncCursor\nasync def save(cursor: AsyncCursor, rows):\n    for row in rows:\n        await cursor.execute('INSERT INTO users (id) VALUES (%s)', (row.id,))\n"
_CHUNK_WORDS = frozenset({"batch", "batches", "batched", "chunk", "chunks", "chunked", "page", "pages", "paged"})
_ADVISORY_LOCK = re.compile(r"pg_(?:try_)?advisory_(?:xact_)?(?:lock|unlock)(?:_shared|_all)?", re.IGNORECASE)


@final
class NoPsycopgExecutionInLoop(Rule):
    id = "no-psycopg-execution-in-loop"
    code = "SARJ560"
    documentation = RuleDocumentation(
        aliases=("prefer-psycopg-executemany",),
        default_level=Severity.ERROR,
        summary="Use bounded bulk queries instead of executing Psycopg operations inside item loops.",
        rationale="Executing a database operation for each input item makes round trips scale with collection size, including loops that prepare each row before executing.",
        remediation="Collect inputs and use a bounded set-based query, typed bulk store operation or executemany batch. Preserve tenant checks, revision predicates, transaction boundaries, returned rows, ordering and deliberate sequential effects.",
        category=RuleCategory.PERFORMANCE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "A call that hands a pool, connection or cursor and a t-string to a function counts as an execute call.",
            "Checks import-proven Psycopg execute calls in for/async-for bodies and repeated comprehension expressions, including injected pools, connections and cursors. Explicit executemany batch loops remain valid for bounded chunking.",
            "In-memory preparation, one-shot iteration inputs, known zero/single-item loops, deferred nested functions, unrelated execute methods and generated code are excluded. While retry/stream loops and interprocedural helper execution are not inferred.",
            "A serial loop of one invariant parameterized write on a typed cursor parameter receives the specific executemany message instead of the general one at the same call. Unknown SQL and result-consuming loops still require bulk-query review; no automatic rewrite changes database semantics.",
            "Only a synchronous for loop with one discarded execute call on an import-proven typed Psycopg Cursor or AsyncCursor parameter is inspected. The query must be one literal INSERT, UPDATE or DELETE with placeholders and loop-dependent bound parameters.",
            "RETURNING, queries, dynamic SQL, extra execute options, async streams, loop else clauses, additional statements and per-row exception or transaction contexts are excluded. Connection.execute is excluded because connections do not expose the same executemany API.",
            "No automatic batching or performance claim is made for a particular workload. Advisory severity preserves deliberately sequential database effects; exact suppressions document those contracts.",
            "Generated/vendor sources are excluded; maintained tests are checked. Stable aliases and cursors acquired through context managers are intentionally outside the initial proof boundary.",
            "Cursor state reads, iteration and opaque cursor escapes are excluded: executemany accumulates rowcount and can change observable execution interleaving.",
            "In statement loops the general message skips a query built from the loop target, a literal PostgreSQL advisory-lock call, chunk-shaped iteration identified by batch, chunk or page names, and a fixed iteration count: a literal container or a range of integer literals. Comprehension detection and the specific executemany message retain their existing scope.",
            "A statement loop that awaits or schedules (`asyncio.TaskGroup.create_task`, `asyncio.create_task`) a same-module helper, or fans it out via `asyncio.gather` / task-creation comprehension, with an argument built from the loop target is reported when the helper's own body executes an import-proven Psycopg statement other than an advisory lock. Tests, test support and loops over uppercase constants are outside this helper proof. Helpers resolve to module functions, methods reached through self, and methods of a same-module class constructed in the call or bound once to a local. Loops with an early exit, an else clause, or a try around the call are excluded because they often isolate failures or stop at the first match, and so is a one-item literal collection passed to a bulk helper as a per-item fallback.",
        ),
        examples={
            "per-item-write": RuleExample(
                title="A connection executes once per item",
                outcome=ExampleOutcome.MATCH,
                files={"app/store.py": _BAD},
                focus_path="app/store.py",
                expected_count=1,
                public=True,
            ),
            "set-based-write": RuleExample(
                title="One query consumes the collected identifiers",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/store.py": _GOOD},
                focus_path="app/store.py",
                expected_count=0,
                public=True,
            ),
            "serial-execute": RuleExample(
                scenario="executemany",
                title="Batch the same parameterized statement",
                outcome=ExampleOutcome.MATCH,
                files={"app/user_store.py": _EXECUTEMANY_BAD},
                focus_path="app/user_store.py",
                expected_count=1,
                public=True,
            ),
            "batch-execute": RuleExample(
                scenario="executemany",
                title="Use the cursor's batch API",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/user_store.py": "from psycopg import AsyncCursor\nasync def save(cursor: AsyncCursor, rows):\n    await cursor.executemany('INSERT INTO users (id) VALUES (%s)', [(row.id,) for row in rows])\n"
                },
                focus_path="app/user_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None:
            return []
        findings = self._batchable_writes(context)
        specific_positions = {(finding.line, finding.col) for finding in findings}
        executions = psycopg_execution_calls(context, include_injected=True, include_probes=False)
        calls = [call for call in executions if not _executes_many(call) and _repeated(call, context)]
        unique = {(call.lineno, call.col_offset): call for call in calls}
        findings.extend(
            Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                self.code,
                "This item loop executes a Psycopg operation per iteration; collect inputs and prefer a bounded bulk query or bulk store method, preserving transaction, result and failure semantics.",
                severity=Severity.ERROR,
            )
            for call in unique.values()
            if not context.suppressions.is_suppressed(call.lineno, self.code)
            and (call.lineno, call.col_offset + 1) not in specific_positions
        )
        findings.extend(
            Diagnostic(
                context.path,
                found.call.lineno,
                found.call.col_offset + 1,
                self.code,
                f"This item loop awaits `{found.helper.name}`, which executes a Psycopg statement, once per item; pass the collected items to one bounded bulk statement instead, preserving transaction, result and failure semantics.",
                severity=Severity.ERROR,
            )
            for found in {
                (found.call.lineno, found.call.col_offset): found
                for found in _helper_calls_in_loops(context, executions)
            }.values()
            if not context.suppressions.is_suppressed(found.call.lineno, self.code)
            and (found.call.lineno, found.call.col_offset) not in unique
        )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))

    def _batchable_writes(self, context: PythonFileContext) -> list[Diagnostic]:
        findings: list[Diagnostic] = []
        for loop in context.nodes(ast.For):
            if (candidate := discarded_call(loop)) is None:
                continue
            call, awaited = candidate
            if (
                not isinstance(call.func, ast.Attribute)
                or call.func.attr != "execute"
                or not isinstance(call.func.value, ast.Name)
                or call.keywords
                or (parameters := _parameters(call.args)) is None
            ):
                continue
            provenance = context.static_resource_provenance
            qualified = _cursor_contract(call.func.value, call, context, provenance)
            if (
                qualified not in {"psycopg.Cursor", "psycopg.AsyncCursor"}
                or awaited != (qualified == "psycopg.AsyncCursor")
                or not _cursor_uses_are_batch_safe(call.func.value, call, context, provenance)
                or (query := sql_query(call.args[0], context.imports)) is None
            ):
                continue
            from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

            if (
                not isinstance(query, exp.Insert | exp.Update | exp.Delete)
                or query.find(exp.Returning) is not None
                or query.find(exp.Placeholder) is None
                or not depends_on_target(parameters, loop.target)
                or context.suppressions.is_suppressed(call.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message="This loop repeats one parameterized Psycopg write without row results; prefer the existing bulk store command or bounded `cursor.executemany()` batches, preserving transaction and failure semantics.",
                )
            )
        return findings


type _Function = ast.FunctionDef | ast.AsyncFunctionDef


def _parameters(arguments: Sequence[ast.expr]) -> ast.expr | None:
    match arguments:
        case [query]:
            return template_parameters(query)
        case [_, parameters]:
            return parameters
        case _:
            return None


@final
@dataclass(frozen=True, slots=True)
class _HelperCall:
    call: ast.Call
    helper: _Function


def _helper_calls_in_loops(context: PythonFileContext, executions: Sequence[ast.Call]) -> Iterator[_HelperCall]:
    helpers = frozenset(
        function
        for call in executions
        if (function := _enclosing_function(call, context)) is not None and not _advisory_lock(call, context)
    )
    if not helpers or context.tree is None or is_test_path(context.path) or is_test_support_path(context.path):
        return
    resolver = _HelperResolver(context.tree)
    task_group_names_by_fn: dict[_Function, frozenset[str]] = {}
    for loop in context.nodes(ast.For, ast.AsyncFor):
        if not _open_item_loop(loop):
            continue
        owner = _enclosing_function(loop, context)
        task_groups = _task_group_names(owner, context, task_group_names_by_fn)
        for node in _loop_body_nodes(loop):
            if (scheduled := _awaited_or_scheduled_call(node, context, task_groups)) is None:
                continue
            helper = resolver.resolve(scheduled, owner)
            if helper in helpers and helper is not owner and _per_item_argument(scheduled, loop.target):
                yield _HelperCall(scheduled, helper)
    yield from _gather_helper_calls(context, helpers, resolver)
    yield from _task_comp_helper_calls(context, helpers, resolver, task_group_names_by_fn)


def _task_group_names(
    owner: _Function | None,
    context: PythonFileContext,
    cache: dict[_Function, frozenset[str]],
) -> frozenset[str]:
    if owner is None:
        return frozenset()
    if (value := cache.get(owner)) is not None:
        return value
    names: set[str] = set()
    for node in walk_ast(owner):
        if not isinstance(node, ast.AsyncWith):
            continue
        for item in node.items:
            if (
                isinstance(item.context_expr, ast.Call)
                and isinstance(item.optional_vars, ast.Name)
                and context.module_imports.resolved_qualified_name(item.context_expr.func) == "asyncio.TaskGroup"
            ):
                names.add(item.optional_vars.id)
    found = frozenset(names)
    cache[owner] = found
    return found


def _awaited_or_scheduled_call(
    node: ast.AST,
    context: PythonFileContext,
    task_groups: frozenset[str],
) -> ast.Call | None:
    match node:
        case ast.Await(value=ast.Call() as call):
            return call
        case ast.Call() as call:
            return _scheduled_coroutine_call(call, context, task_groups)
        case _:
            return None


def _scheduled_coroutine_call(
    call: ast.Call,
    context: PythonFileContext,
    task_groups: frozenset[str],
) -> ast.Call | None:
    if not call.args or not isinstance(call.args[0], ast.Call):
        return None
    if context.module_imports.resolved_qualified_name(call.func) == "asyncio.create_task":
        return call.args[0]
    match call.func:
        case ast.Attribute(value=ast.Name(id=group_name), attr="create_task") if group_name in task_groups:
            return call.args[0]
        case _:
            return None


def _gather_helper_calls(
    context: PythonFileContext,
    helpers: frozenset[_Function],
    resolver: _HelperResolver,
) -> Iterator[_HelperCall]:
    for call in context.nodes(ast.Call):
        if context.module_imports.resolved_qualified_name(call.func) != "asyncio.gather":
            continue
        owner = _enclosing_function(call, context)
        for arg in call.args:
            if not isinstance(arg, ast.Starred) or not isinstance(arg.value, ast.GeneratorExp | ast.ListComp):
                continue
            comp = arg.value
            if (
                isinstance(comp.elt, ast.Call)
                and (found := _matched_comp_helper(comp.elt, comp.generators, owner, helpers, resolver)) is not None
            ):
                yield found


def _task_comp_helper_calls(
    context: PythonFileContext,
    helpers: frozenset[_Function],
    resolver: _HelperResolver,
    task_group_names_by_fn: dict[_Function, frozenset[str]],
) -> Iterator[_HelperCall]:
    for comp in context.nodes(ast.ListComp, ast.GeneratorExp):
        if not isinstance(comp.elt, ast.Call):
            continue
        owner = _enclosing_function(comp, context)
        task_groups = _task_group_names(owner, context, task_group_names_by_fn)
        scheduled = _scheduled_coroutine_call(comp.elt, context, task_groups)
        if (
            scheduled is not None
            and (found := _matched_comp_helper(scheduled, comp.generators, owner, helpers, resolver)) is not None
        ):
            yield found


def _matched_comp_helper(
    call: ast.Call,
    generators: Sequence[ast.comprehension],
    owner: _Function | None,
    helpers: frozenset[_Function],
    resolver: _HelperResolver,
) -> _HelperCall | None:
    if not _open_comp_generators(generators):
        return None
    helper = resolver.resolve(call, owner)
    if helper in helpers and helper is not owner and any(_per_item_argument(call, gen.target) for gen in generators):
        return _HelperCall(call, helper)
    return None


def _open_comp_generators(generators: Sequence[ast.comprehension]) -> bool:
    if not generators or _at_most_once(generators):
        return False
    return not any(
        _fixed_iteration(gen.iter) or _constant_name(gen.iter) or _chunk_comp_generator(gen) for gen in generators
    )


def _chunk_comp_generator(gen: ast.comprehension) -> bool:
    if isinstance(gen.iter, ast.Call):
        return _chunk_name(unqualified_name(gen.iter.func))
    return (
        isinstance(gen.target, ast.Name)
        and isinstance(gen.iter, ast.Name)
        and _chunk_name(gen.target.id)
        and _chunk_name(gen.iter.id)
    )


def _open_item_loop(loop: ast.For | ast.AsyncFor) -> bool:
    return not (
        loop.orelse
        or _fixed_iteration(loop.iter)
        or _constant_name(loop.iter)
        or _chunk_iteration(loop)
        or any(
            isinstance(node, ast.Break | ast.Return | ast.Raise | ast.Try | ast.TryStar) for node in direct_nodes(loop)
        )
    )


def _per_item_argument(call: ast.Call, target: ast.expr) -> bool:
    return any(
        depends_on_target(argument, target) and not known_single_iteration(argument)
        for argument in (*call.args, *(keyword.value for keyword in call.keywords))
    )


def _loop_body_nodes(loop: ast.For | ast.AsyncFor) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(loop.body)
    while pending:
        node = pending.pop()
        if isinstance(
            node,
            ast.FunctionDef
            | ast.AsyncFunctionDef
            | ast.ClassDef
            | ast.Lambda
            | ast.ListComp
            | ast.SetComp
            | ast.DictComp
            | ast.GeneratorExp,
        ):
            continue
        yield node
        pending.extend(child_nodes(node))


def _enclosing_function(node: ast.AST, context: PythonFileContext) -> _Function | None:
    parent = context.parents.get(node)
    while parent is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef():
                return parent
            case ast.Lambda() | ast.ClassDef():
                return None
            case _:
                parent = context.parents.get(parent)
    return None


def _executes_many(call: ast.Call) -> bool:
    return terminal_name(call.func) == "executemany"


def _advisory_lock(call: ast.Call, context: PythonFileContext) -> bool:
    query = execution_query(call, context)
    return query is not None and _advisory_lock_query(query, context)


class _HelperResolver:
    def __init__(self, tree: ast.Module) -> None:
        rebound = module_rebindings(tree)
        self._functions: Mapping[str, _Function] = {
            node.name: node
            for node in tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name not in rebound
        }
        self._classes: Mapping[str, ast.ClassDef] = {
            node.name: node for node in tree.body if isinstance(node, ast.ClassDef) and node.name not in rebound
        }
        self._owners: Mapping[_Function, ast.ClassDef] = {
            member: owner
            for owner in self._classes.values()
            for member in owner.body
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef)
        }

    def resolve(self, call: ast.Call, owner: _Function | None) -> _Function | None:
        match call.func:
            case ast.Name(id=name):
                return self._functions.get(name)
            case ast.Attribute(value=ast.Name(id="self"), attr=attribute) if (
                owner is not None
                and (declaring := self._owners.get(owner)) is not None
                and _first_parameter(owner) == "self"
            ):
                return _method(declaring, attribute)
            case ast.Attribute(value=ast.Call(func=ast.Name(id=name)), attr=attribute) if name in self._classes:
                return _method(self._classes[name], attribute)
            case ast.Attribute(value=ast.Name(id=name), attr=attribute) if owner is not None:
                declaring = self._classes.get(_single_local_construction(owner, name) or "")
                return _method(declaring, attribute) if declaring is not None else None
            case _:
                return None


def _first_parameter(function: _Function) -> str | None:
    positional = [*function.args.posonlyargs, *function.args.args]
    return positional[0].arg if positional else None


def _method(owner: ast.ClassDef, name: str) -> _Function | None:
    return next(
        (
            member
            for member in owner.body
            if isinstance(member, ast.FunctionDef | ast.AsyncFunctionDef) and member.name == name
        ),
        None,
    )


def _single_local_construction(function: _Function, name: str) -> str | None:
    stores = [
        node
        for node in walk_ast(function)
        if isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store)
    ]
    if len(stores) != 1:
        return None
    for node in walk_ast(function):
        match node:
            case ast.Assign(targets=[target], value=ast.Call(func=ast.Name(id=constructed))) if target is stores[0]:
                return constructed
            case _:
                pass
    return None


def _constant_name(iterable: ast.expr) -> bool:
    return isinstance(iterable, ast.Name) and iterable.id.lstrip("_").isupper()


def _fixed_iteration(iterable: ast.expr) -> bool:
    match iterable:
        case ast.List(elts=items) | ast.Tuple(elts=items) | ast.Set(elts=items):
            return not any(isinstance(item, ast.Starred) for item in items)
        case ast.Call(func=ast.Name(id="range"), args=arguments, keywords=[]):
            return bool(arguments) and all(
                isinstance(argument, ast.Constant) and type(argument.value) is int for argument in arguments
            )
        case _:
            return False


def _repeated(call: ast.Call, context: PythonFileContext) -> bool:
    child: ast.AST = call
    parent = context.parents.get(child)
    while parent is not None:
        match parent:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                return False
            case ast.For() | ast.AsyncFor() if child in parent.body and not known_single_iteration(parent.iter):
                return not _fixed_iteration(parent.iter) and not _statement_loop_exception(call, parent, context)
            case ast.comprehension() if _comprehension_repeats(parent, child, context):
                return True
            case ast.ListComp() | ast.SetComp() | ast.GeneratorExp() if child is parent.elt and not _at_most_once(
                parent.generators
            ):
                return True
            case ast.DictComp() if child in {parent.key, parent.value} and not _at_most_once(parent.generators):
                return True
            case _:
                pass
        child, parent = parent, context.parents.get(parent)
    return False


def _statement_loop_exception(call: ast.Call, loop: ast.For | ast.AsyncFor, context: PythonFileContext) -> bool:
    if (query := execution_query(call, context)) is None:
        return False
    if any(depends_on_target(part, loop.target) for part in spliced_sql(query)) or _chunk_iteration(loop):
        return True
    return _advisory_lock_query(query, context)


def _advisory_lock_query(query: ast.expr, context: PythonFileContext) -> bool:
    if not any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and "advisory_" in node.value.lower()
        for node in walk_ast(query)
    ):
        return False
    statement = sql_query(query, context.imports)
    if statement is None:
        return False
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- defer sqlglot import until SQL is parsed.

    return any(_ADVISORY_LOCK.fullmatch(function.name) for function in statement.find_all(exp.Anonymous))


def _chunk_iteration(loop: ast.For | ast.AsyncFor) -> bool:
    if isinstance(loop.iter, ast.Call):
        return _chunk_name(unqualified_name(loop.iter.func))
    return (
        isinstance(loop.target, ast.Name)
        and isinstance(loop.iter, ast.Name)
        and _chunk_name(loop.target.id)
        and _chunk_name(loop.iter.id)
    )


def _chunk_name(name: str) -> bool:
    words = name.lower().split("_")
    return words[-1] not in {"id", "ids", "key", "keys"} and not _CHUNK_WORDS.isdisjoint(words)


def _comprehension_repeats(parent: ast.comprehension, child: ast.AST, context: PythonFileContext) -> bool:
    owner = context.parents.get(parent)
    if not isinstance(owner, ast.ListComp | ast.SetComp | ast.DictComp | ast.GeneratorExp):
        return False
    index = owner.generators.index(parent)
    if child in parent.ifs:
        return not _at_most_once(owner.generators[: index + 1])
    return child is parent.iter and index > 0 and not _at_most_once(owner.generators[:index])


def _at_most_once(generators: Sequence[ast.comprehension]) -> bool:
    return any(_empty(item.iter) for item in generators) or all(
        known_single_iteration(item.iter) for item in generators
    )


def _cursor_uses_are_batch_safe(
    receiver: ast.Name, call: ast.Call, context: PythonFileContext, provenance: ResourceProvenance
) -> bool:
    binding = provenance.binding(receiver.id, call)
    for read in provenance.reads.get(receiver.id, ()):
        if provenance.binding(receiver.id, read) is not binding:
            continue
        attribute = context.parents.get(read)
        if not isinstance(attribute, ast.Attribute):
            return False
        invocation = context.parents.get(attribute)
        if (
            attribute.value is not read
            or attribute.attr not in {"execute", "executemany", "close"}
            or not isinstance(invocation, ast.Call)
            or invocation.func is not attribute
        ):
            return False
    return True


def _cursor_contract(
    receiver: ast.Name, call: ast.Call, context: PythonFileContext, provenance: ResourceProvenance
) -> str | None:
    binding = provenance.binding(receiver.id, call)
    if not isinstance(binding, ast.arg) or context.tree is None or provenance.dynamic_namespace or provenance.wildcard:
        return None
    annotation = AnnotationSemantics.parse(binding.annotation)
    if isinstance(annotation, ast.Subscript):
        annotation = annotation.value
    root = annotation.value if isinstance(annotation, ast.Attribute) else annotation
    if isinstance(root, ast.Name) and root.id in provenance.mutated:
        return None
    return context.module_imports.resolved_qualified_name(annotation) if annotation is not None else None
