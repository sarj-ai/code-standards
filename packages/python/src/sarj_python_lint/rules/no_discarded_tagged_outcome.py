from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._generic_payload import plain_parameters
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._tagged_outcomes import Reference, TaggedOutcomes, reference_binding, typing_reference


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
type _Discard = ast.Expr | ast.Assign | ast.AnnAssign
_MAX_DEPTH = 16
_SAFE_METHOD_DECORATORS = frozenset(
    {
        "abc.abstractmethod",
        "typing.override",
        "typing_extensions.override",
        "typing.final",
        "typing_extensions.final",
    }
)
_RECEIVER_WRAPPERS = frozenset({"Annotated", "ClassVar", "Final"})
_BASE = """from typing import Literal
from pydantic import BaseModel
class Accepted(BaseModel):
    kind: Literal['accepted']
    value: str
class Rejected(BaseModel):
    kind: Literal['rejected']
    reason: str
type Outcome = Accepted | Rejected
def check(value: str) -> Outcome:
    return Accepted(kind='accepted', value=value)
"""
_GENERIC_RESULT = """from typing import Annotated, Literal
from pydantic import BaseModel, Field
class Success[T](BaseModel):
    kind: Literal['success'] = 'success'
    value: T
class Error[E](BaseModel):
    kind: Literal['error'] = 'error'
    error: E
class Denied(BaseModel):
    code: Literal['denied'] = 'denied'
    name: str
type Result[T, E] = Annotated[Success[T] | Error[E], Field(discriminator='kind')]
def save(name: str, allowed: bool) -> Result[str, Denied]:
    return Success[str](value=name) if allowed else Error[Denied](error=Denied(name=name))
"""
_METHOD_BASE = """from typing import Annotated, Literal, Protocol
from pydantic import BaseModel, Field
class Ok[T](BaseModel):
    status: Literal['ok'] = 'ok'
    data: T
class Err[E](BaseModel):
    status: Literal['error'] = 'error'
    error: E
class StoreError(BaseModel):
    code: str
type Result[T, E] = Annotated[Ok[T] | Err[E], Field(discriminator='status')]
class ChannelStore(Protocol):
    async def upsert(self, channel_id: str) -> Result[None, StoreError]: ...
"""


@dataclass(frozen=True)
class _FunctionSource:
    context: PythonFileContext
    function: _Function
    owner_class: ast.ClassDef | None = None


@final
class NoDiscardedTaggedOutcome(ProjectRule):
    id = "no-discarded-tagged-outcome"
    code = "SARJ548"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Handle a returned tagged outcome instead of discarding it.",
        rationale=(
            "A tagged return union makes possible outcomes visible in the type contract. Discarding the value "
            "bypasses the caller's opportunity to handle its alternatives, including a declared failure."
        ),
        remediation=(
            "Use or forward the returned outcome. Handle its variants with match and a typed exhaustive "
            "fallback such as assert_never; preserve payloads and side effects. Do not delete the operation "
            "or hide the result behind a dummy assignment."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Blocking review policy for standalone synchronous calls and directly awaited async calls to stable source-visible module functions and method calls on annotated receivers (self.<attr>, parameters, annotated locals, a name a for loop unpacks from a local or parameter annotated as list[tuple[...]] with matching arity, or self) whose type resolves through the project index to a first-party class or Protocol. The return must resolve to at least two direct Pydantic, dataclass or required TypedDict variants sharing a string or Boolean Literal discriminator with disjoint values. No name such as Result or Error establishes proof.",
            "Module-local and prepared-project absolute imports, quoted bare aliases and PEP 604 returns, unquoted typing.Union and Annotated, and bounded type aliases are supported. Simple same-module callable assignment aliases are followed only through unique, earlier bindings with no escapes or mutations. Method checks accept undecorated methods as well as @abstractmethod, @override and @final, and exclude test paths. Ordinary PEP 695 function parameters and explicitly specialized records/aliases are supported when tags and variant identities are independent of payload parameters. Parameter-dependent variants/tags, bounded/defaulted/variadic parameters, incorrect arity, quoted typing-wrapper combinations, unresolved or third-party receivers, arbitrarily decorated functions or methods, re-exports, optional/scalar branches, dynamic namespaces, rebound or escaped callable identities, generator functions and unsupported annotations abstain.",
            "Named assignments, returned, passed or conditionally consumed results are preserved. A direct assignment to the single underscore target is an explicit discard and is reviewed. An unawaited async call belongs to coroutine checks. Direct class-body execution, generated sources and opaque providers are excluded. Assignment aliases of imported functions, callbacks, factories and forward alias declarations remain outside the proof. This rule identifies discarding; it does not prove that an assignment handles every variant or infer expected failure from a record name.",
            "String or Boolean Literal tags must be direct instance fields on every variant and retain their original class-scope binding. Existing Boolean wire discriminators remain valid; the analyzer does not rename tags or impose Success/Error class names. Quoted field tags remain outside the proof; quoted module return annotations retain their source declaration anchor. Dynamic fields, optional TypedDict fields, other tag types, computed Literal values and multi-field discriminator hierarchies are not inferred. A discriminator does not prove JSON serialization for arbitrary payloads. No automatic rewrite changes call behavior or error handling.",
        ),
        examples={
            "discarded-callable-alias": RuleExample(
                scenario="callable-alias-consumption",
                title="A stable alias still returns an outcome that needs handling",
                outcome=ExampleOutcome.MATCH,
                files={"app/outcomes.py": _GENERIC_RESULT + "persist = save\npersist('record-7', False)\n"},
                focus_path="app/outcomes.py",
                expected_count=1,
                public=True,
            ),
            "forwarded-callable-alias": RuleExample(
                scenario="callable-alias-consumption",
                title="The alias result is propagated to its caller",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/outcomes.py": _GENERIC_RESULT
                    + "persist = save\ndef run() -> Result[str, Denied]:\n    return persist('record-7', False)\n"
                },
                focus_path="app/outcomes.py",
                expected_count=0,
                public=True,
            ),
            "discarded-outcome": RuleExample(
                title="A tagged outcome is discarded",
                outcome=ExampleOutcome.MATCH,
                files={"app/outcomes.py": _BASE + "check('value')\n"},
                focus_path="app/outcomes.py",
                expected_count=1,
                public=True,
            ),
            "forwarded-outcome": RuleExample(
                title="The caller forwards the outcome",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/outcomes.py": _BASE + "def run() -> Outcome:\n    return check('value')\n"},
                focus_path="app/outcomes.py",
                expected_count=0,
                public=True,
            ),
            "discarded-generic-result": RuleExample(
                scenario="generic-result-consumption",
                title="A returned generic success/error contract is discarded",
                outcome=ExampleOutcome.MATCH,
                files={"app/outcomes.py": _GENERIC_RESULT + "save('record-7', False)\n"},
                focus_path="app/outcomes.py",
                expected_count=1,
                public=True,
            ),
            "forwarded-generic-result": RuleExample(
                scenario="generic-result-consumption",
                title="The caller propagates the complete generic result",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/outcomes.py": _GENERIC_RESULT
                    + "def run(name: str, allowed: bool) -> Result[str, Denied]:\n    return save(name, allowed)\n"
                },
                focus_path="app/outcomes.py",
                expected_count=0,
                public=True,
            ),
            "discarded-method-outcome": RuleExample(
                scenario="method-outcome-consumption",
                title="A tagged outcome returned by a method on an annotated receiver is discarded",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/worker.py": _METHOD_BASE
                    + "class Worker:\n"
                    + "    def __init__(self, store: ChannelStore) -> None:\n"
                    + "        self._store: ChannelStore = store\n"
                    + "    async def sync(self, channel_id: str) -> None:\n"
                    + "        await self._store.upsert(channel_id)\n"
                },
                focus_path="app/worker.py",
                expected_count=1,
                public=True,
            ),
            "handled-method-outcome": RuleExample(
                scenario="method-outcome-consumption",
                title="The caller matches the method outcome variants",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/worker.py": _METHOD_BASE
                    + "class Worker:\n"
                    + "    def __init__(self, store: ChannelStore) -> None:\n"
                    + "        self._store: ChannelStore = store\n"
                    + "    async def sync(self, channel_id: str) -> Result[None, StoreError]:\n"
                    + "        match await self._store.upsert(channel_id):\n"
                    + "            case Ok() as ok_result:\n"
                    + "                return ok_result\n"
                    + "            case Err() as err_result:\n"
                    + "                return err_result\n"
                },
                focus_path="app/worker.py",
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
        analysis = _OutcomeCalls(context)
        findings: list[Diagnostic] = []
        for statement in context.nodes(ast.Expr, ast.Assign, ast.AnnAssign):
            if not _direct_discard(statement) or context.suppressions.is_suppressed(statement.lineno, self.code):
                continue
            severity = analysis.discarded_severity(statement)
            if severity is not None:
                findings.append(
                    Diagnostic(
                        context.path,
                        statement.lineno,
                        statement.col_offset + 1,
                        self.code,
                        "This call returns a tagged outcome that is discarded; use or forward it and handle its variants explicitly.",
                        severity=severity,
                    )
                )
        return sorted(findings, key=lambda finding: (finding.line, finding.col))


def _direct_discard(statement: _Discard) -> bool:
    match statement:
        case ast.Expr() | ast.Assign(targets=[ast.Name(id="_")]) | ast.AnnAssign(target=ast.Name(id="_")):
            return True
        case _:
            return False


@final
class _OutcomeCalls:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.tagged = TaggedOutcomes(context)
        self.outcomes: dict[_Function, bool] = {}
        self.generator_owners: dict[Path, set[ast.AST | None]] = {}

    def discarded_severity(self, statement: _Discard) -> Literal[Severity.ERROR] | None:
        value = statement.value
        awaited = isinstance(value, ast.Await)
        call = value.value if isinstance(value, ast.Await) else value
        if not isinstance(call, ast.Call) or isinstance(
            self.context.static_resource_provenance.scope(call), ast.ClassDef
        ):
            return None
        if (source := self._function_source(call.func)) is not None:
            return Severity.ERROR if self._is_discarded_source(source, awaited=awaited) else None
        if is_test_path(self.context.path) or is_test_support_path(self.context.path):
            return None
        method_source = self._method_source(call.func)
        if method_source is not None and self._is_discarded_source(method_source, awaited=awaited):
            return Severity.ERROR
        return None

    def _is_discarded_source(self, source: _FunctionSource, *, awaited: bool) -> bool:
        if isinstance(source.function, ast.AsyncFunctionDef) != awaited:
            return False
        function = source.function
        if function not in self.outcomes:
            parameters = _combined_type_parameters(function, source.owner_class)
            identity_ok = source.owner_class is not None or _callable_identity(source.context, function)
            self.outcomes[function] = (
                function.returns is not None
                and parameters is not None
                and identity_ok
                and self._non_generator(source)
                and bool(self.tagged.variants(Reference(source.context, function.returns, function, parameters)))
            )
        return self.outcomes[function]

    def _method_source(self, expression: ast.expr) -> _FunctionSource | None:
        provenance = self.context.static_resource_provenance
        if provenance.dynamic_namespace or provenance.wildcard or not isinstance(expression, ast.Attribute):
            return None
        if (target_class := self._receiver_class(expression.value)) is None:
            return None
        owner_ctx, class_def = target_class
        return self._lookup_method(owner_ctx, class_def, expression.attr, frozenset())

    def _receiver_class(self, receiver: ast.expr) -> tuple[PythonFileContext, ast.ClassDef] | None:
        match receiver:
            case ast.Name(id="self"):
                enclosing = _enclosing_class(receiver, self.context)
                return (self.context, enclosing) if enclosing is not None else None
            case ast.Attribute(value=ast.Name(id="self"), attr=attr_name):
                if (enclosing := _enclosing_class(receiver, self.context)) is None:
                    return None
                annotation = _class_attribute_annotation(enclosing, attr_name)
                return self._resolve_class_annotation(annotation, enclosing) if annotation is not None else None
            case ast.Name(id=var_name):
                annotation = _variable_annotation(var_name, receiver, self.context) or _loop_item_annotation(
                    var_name, receiver, self.context
                )
                return self._resolve_class_annotation(annotation, receiver) if annotation is not None else None
            case _:
                return None

    def _resolve_class_annotation(
        self, annotation: ast.expr, anchor: ast.AST
    ) -> tuple[PythonFileContext, ast.ClassDef] | None:
        node = self.context.annotation_semantics.parse(annotation)
        if node is None:
            return None
        node = _unwrap_receiver_annotation(node, self.context, anchor)
        head = node.value if isinstance(node, ast.Subscript) else node
        return self._resolve_class_expr(self.context, head, anchor)

    def _resolve_class_expr(
        self, owner: PythonFileContext, expression: ast.expr, anchor: ast.AST
    ) -> tuple[PythonFileContext, ast.ClassDef] | None:
        if not isinstance(expression, ast.Name | ast.Attribute):
            return None
        if isinstance(expression, ast.Name) and owner.tree is not None:
            binding = reference_binding(owner, expression, anchor)
            if isinstance(binding, ast.ClassDef) and owner.parents.get(binding) is owner.tree:
                return (owner, binding) if self.tagged.stable(owner, binding.name) else None
        found = self.tagged.declared_class(owner, expression)
        return (found.context, found.node) if found is not None else None

    def _lookup_method(
        self,
        owner: PythonFileContext,
        class_def: ast.ClassDef,
        method_name: str,
        seen: frozenset[tuple[Path, str]],
    ) -> _FunctionSource | None:
        key = (owner.path, class_def.name)
        if key in seen or len(seen) >= _MAX_DEPTH:
            return None
        methods = [
            node
            for node in class_def.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == method_name
        ]
        if len(methods) == 1:
            method = methods[0]
            if not _method_decorators_safe(method, owner):
                return None
            return _FunctionSource(owner, method, class_def)
        if len(methods) > 1:
            return None
        next_seen = seen | {key}
        for base in class_def.bases:
            base_head = base.value if isinstance(base, ast.Subscript) else base
            resolved_base = self._resolve_class_expr(owner, base_head, class_def)
            if resolved_base is None:
                continue
            found = self._lookup_method(resolved_base[0], resolved_base[1], method_name, next_seen)
            if found is not None:
                return found
        return None

    def _non_generator(self, source: _FunctionSource) -> bool:
        owner = source.context
        if owner.path not in self.generator_owners:
            self.generator_owners[owner.path] = {
                owner.static_resource_provenance.scope(node) for node in owner.nodes(ast.Yield, ast.YieldFrom)
            }
        return source.function not in self.generator_owners[owner.path]

    def _function_source(self, expression: ast.expr) -> _FunctionSource | None:
        provenance = self.context.static_resource_provenance
        if provenance.dynamic_namespace or provenance.wildcard:
            return None
        local = self._local_function(expression)
        if local is not None:
            return local
        if provenance.runtime_import_name(expression) is None:
            return None
        return self._imported_function(expression)

    def _local_function(self, expression: ast.expr) -> _FunctionSource | None:
        seen: set[ast.AST] = set()
        while isinstance(expression, ast.Name):
            binding = self.context.static_resource_provenance.runtime_binding(expression.id, expression)
            if not isinstance(binding, ast.Name):
                break
            if (
                binding in seen
                or len(seen) >= _MAX_DEPTH
                or (binding.lineno, binding.col_offset) >= (expression.lineno, expression.col_offset)
            ):
                return None
            seen.add(binding)
            assignment = self.context.parents.get(binding)
            if (
                not isinstance(assignment, ast.Assign | ast.AnnAssign)
                or not isinstance(assignment.value, ast.Name)
                or _simple_callable_alias(self.context, assignment.value) is not binding
            ):
                return None
            expression = assignment.value
        else:
            return None
        if not isinstance(binding, ast.FunctionDef | ast.AsyncFunctionDef):
            return None
        if seen and binding.lineno >= expression.lineno:
            return None
        if self.context.parents.get(binding) is not self.context.tree or not self.tagged.stable(
            self.context, binding.name
        ):
            return None
        if binding.decorator_list:
            return None
        return _FunctionSource(self.context, binding)

    def _imported_function(self, expression: ast.expr) -> _FunctionSource | None:
        unit = self.tagged.contracts.unit
        symbol = self.tagged.contracts.project.resolve(unit, expression) if unit is not None else None
        owner = self.tagged.provider(symbol.module) if symbol is not None else None
        if owner is None or owner.tree is None or symbol is None or not self.tagged.stable(owner, symbol.name):
            return None
        functions = [
            node
            for node in owner.tree.body
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == symbol.name
        ]
        if len(functions) != 1 or functions[0].decorator_list:
            return None
        return _FunctionSource(owner, functions[0])


def _callable_identity(context: PythonFileContext, function: _Function) -> bool:
    provenance = context.static_resource_provenance
    pending: list[_Function | ast.Name] = [function]
    seen: set[ast.AST] = set()
    while pending:
        binding = pending.pop()
        if binding in seen:
            continue
        if len(seen) >= _MAX_DEPTH:
            return False
        seen.add(binding)
        name = binding.id if isinstance(binding, ast.Name) else binding.name
        if name in provenance.mutated or name in provenance.external_bindings:
            return False
        for read in provenance.binding_reads(name, binding):
            parent = context.parents.get(read)
            if isinstance(parent, ast.Call) and parent.func is read:
                continue
            target = _simple_callable_alias(context, read)
            if target is None:
                return False
            pending.append(target)
    return True


def _simple_callable_alias(context: PythonFileContext, read: ast.Name) -> ast.Name | None:
    assignment = context.parents.get(read)
    if not isinstance(assignment, ast.Assign | ast.AnnAssign) or assignment.value is not read:
        return None
    if not isinstance(context.parents.get(assignment), ast.Module | ast.FunctionDef | ast.AsyncFunctionDef):
        return None
    targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
    if len(targets) != 1 or not isinstance(targets[0], ast.Name):
        return None
    target = targets[0]
    return target if context.static_resource_provenance.binding(target.id, target) is target else None


def _combined_type_parameters(function: _Function, owner_class: ast.ClassDef | None) -> frozenset[str] | None:
    if (fn_params := plain_parameters(function.type_params)) is None:
        return None
    if owner_class is None:
        return fn_params
    class_params = plain_parameters(owner_class.type_params)
    return None if class_params is None else fn_params | class_params


def _enclosing_class(node: ast.AST, context: PythonFileContext) -> ast.ClassDef | None:
    current = context.parents.get(node)
    while current is not None:
        if isinstance(current, ast.ClassDef):
            return current
        current = context.parents.get(current)
    return None


def _class_attribute_annotation(class_def: ast.ClassDef, attr_name: str) -> ast.expr | None:
    matches: list[ast.expr] = []
    for stmt in class_def.body:
        if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name) and stmt.target.id == attr_name:
            matches.append(stmt.annotation)
        elif isinstance(stmt, ast.FunctionDef) and stmt.name == "__init__":
            matches.extend(
                node.annotation
                for node in walk_ast(stmt)
                if isinstance(node, ast.AnnAssign)
                and isinstance(node.target, ast.Attribute)
                and isinstance(node.target.value, ast.Name)
                and node.target.value.id == "self"
                and node.target.attr == attr_name
            )
    return matches[0] if len(matches) == 1 else None


def _variable_annotation(name: str, anchor: ast.Name, context: PythonFileContext) -> ast.expr | None:
    match context.static_resource_provenance.runtime_binding(name, anchor):
        case ast.arg(annotation=annotation):
            return annotation
        case ast.Name() as binding if name not in context.binding_inventory.mutated:
            parent = context.parents.get(binding)
            if isinstance(parent, ast.AnnAssign) and parent.target is binding:
                return parent.annotation
        case _:
            pass
    return None


def _loop_item_annotation(name: str, anchor: ast.Name, context: PythonFileContext) -> ast.expr | None:
    loop = _binding_loop(name, anchor, context)
    if loop is None or not isinstance(loop.target, ast.Tuple) or not isinstance(loop.iter, ast.Name):
        return None
    positions = [index for index, item in enumerate(loop.target.elts) if isinstance(item, ast.Name) and item.id == name]
    if len(positions) != 1 or not all(isinstance(item, ast.Name) for item in loop.target.elts):
        return None
    target = loop.target.elts[positions[0]]
    writes = context.runtime_bindings.lookup(context.binding_inventory.scope(loop), name)
    if (
        writes is None
        or target not in writes
        or name in context.binding_inventory.mutated
        or any(write is not target and _within(write, loop, context) for write in writes)
    ):
        return None
    items = _builtin_list_of_tuple(
        context.annotation_semantics.parse(_variable_annotation(loop.iter.id, loop.iter, context)), loop.iter, context
    )
    return items[positions[0]] if items is not None and len(items) == len(loop.target.elts) else None


def _binding_loop(name: str, anchor: ast.Name, context: PythonFileContext) -> ast.For | None:
    scope = context.binding_inventory.scope(anchor)
    current: ast.AST = anchor
    while (parent := context.parents.get(current)) is not None and parent is not scope:
        if (
            isinstance(parent, ast.For)
            and current in parent.body
            and any(isinstance(node, ast.Name) and node.id == name for node in walk_ast(parent.target))
        ):
            return parent
        current = parent
    return None


def _within(node: ast.AST, ancestor: ast.AST, context: PythonFileContext) -> bool:
    current: ast.AST | None = node
    while current is not None:
        if current is ancestor:
            return True
        current = context.parents.get(current)
    return False


def _builtin_list_of_tuple(
    annotation: ast.expr | None, anchor: ast.AST, context: PythonFileContext
) -> list[ast.expr] | None:
    match annotation:
        case ast.Subscript(
            value=ast.Name(id="list"), slice=ast.Subscript(value=ast.Name(id="tuple"), slice=ast.Tuple(elts=items))
        ) if all(_builtin(builtin, anchor, context) for builtin in ("list", "tuple")) and not any(
            isinstance(item, ast.Starred) or (isinstance(item, ast.Constant) and item.value is Ellipsis)
            for item in items
        ):
            return items
        case _:
            return None


def _builtin(name: str, anchor: ast.AST, context: PythonFileContext) -> bool:
    provenance = context.static_resource_provenance
    return (
        context.imports.builtin_is_unshadowed(name)
        and provenance.binding(name, anchor) is None
        and provenance.builtin_namespace_untouched
    )


def _unwrap_receiver_annotation(node: ast.expr, context: PythonFileContext, anchor: ast.AST) -> ast.expr:
    current = node
    for _ in range(_MAX_DEPTH):
        if not isinstance(current, ast.Subscript):
            break
        qualified = typing_reference(context, current.value, anchor)
        symbol = qualified.rpartition(".")[2] if qualified is not None else None
        if symbol not in _RECEIVER_WRAPPERS:
            break
        if symbol == "Annotated" and isinstance(current.slice, ast.Tuple) and current.slice.elts:
            current = current.slice.elts[0]
        elif symbol in {"ClassVar", "Final"}:
            current = current.slice
        else:
            break
    return current


def _method_decorators_safe(method: _Function, owner: PythonFileContext) -> bool:
    for decorator in method.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if owner.module_imports.resolved_qualified_name(target) not in _SAFE_METHOD_DECORATORS:
            return False
    return True
