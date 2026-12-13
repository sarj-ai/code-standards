from __future__ import annotations

import ast
from typing import TYPE_CHECKING, ClassVar, override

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
from sarj_python_lint.rules._async_lifecycle import (
    child_owner_member as _child_owner_member,
    child_owner_namespaces as _child_owner_namespaces,
    method_receiver as _method_receiver,
)


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._resource_provenance import ResourceProvenance


_BAD = "import subprocess\ndef run(args):\n    process = subprocess.Popen(args)\n    try:\n        process.communicate(timeout=1)\n    except subprocess.TimeoutExpired:\n        process.kill()\n"
_REAP_METHODS = frozenset({"wait", "communicate", "poll", "_wait", "_try_wait", "_internal_poll", "__exit__"})
_GLOBAL_REAPERS = frozenset({"wait", "waitpid", "waitid", "wait3", "wait4"})
_WAIT_METHODS = frozenset({"wait", "communicate"})
_BOUND_SETTERS = frozenset({"__setattr__", "__delattr__", "__getattribute__"})


class SubprocessKillWithoutReap(Rule):
    id: str = "subprocess-kill-without-reap"
    code: str = "SARJ464"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Reap a locally owned subprocess after killing it on timeout.",
        rationale="Sending a kill signal does not wait for process termination or collect the exit status; deterministic cleanup still requires waiting or communication.",
        remediation="After kill(), call communicate() when owning captured pipes, or wait() when output is handled separately; an enclosing Popen context manager can also own cleanup.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Requires every local binding to be None, a subprocess.Popen call, a call to a same-module undecorated function annotated to return Popen, or a loop over a name annotated as a list, tuple or Sequence of Popen, and a resolved TimeoutExpired handler ending with a direct kill() after that process's direct or asyncio.to_thread/run_in_executor wait or communicate.",
            "Borrowed processes, unannotated factories, context-managed ownership, aliases, escaped handles or cleanup callbacks, handles passed to anything but a same-module function that only calls methods or reads attributes, and any later wait/communicate/poll are excluded conservatively.",
            "Only direct timeout handlers are checked. Cross-function lifecycle, fields, dynamic mutation, arbitrary exit paths, and generated files are not analyzed. Choosing wait versus communicate requires reviewing output ownership.",
            "Visible os child-reaper imports/calls and SIGCHLD ownership exclude the file. Later internal Popen cleanup helpers are recognized conservatively, without recommending private APIs.",
            "Visible namespace APIs, frame/module introspection, code mutation and bound attribute setters invalidate the file's provenance proof.",
        ),
        examples={
            "unreaped-child": RuleExample(
                title="Killing does not complete cleanup",
                outcome=ExampleOutcome.MATCH,
                files={"app/processes.py": _BAD},
                focus_path="app/processes.py",
                expected_count=1,
                public=True,
            ),
            "reaped-child": RuleExample(
                title="Drain and wait after killing",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/processes.py": _BAD + "        process.communicate()\n"},
                focus_path="app/processes.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description: str = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "kill" not in context.symbol_source
            or context.generated
            or context.tree is None
            or _global_child_owner(context)
        ):
            return []
        provenance = context.static_resource_provenance
        findings: list[Diagnostic] = []
        for handler in context.nodes(ast.ExceptHandler):
            call = _unreaped_kill(context, provenance, handler)
            if call is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.ERROR,
                    message="this Popen timeout handler kills the child without a subsequent reap; call communicate() for owned pipes or wait() when output is handled separately",
                )
            )
        return findings


def _global_child_owner(context: PythonFileContext) -> bool:
    namespaces = _child_owner_namespaces(context)
    for node in context.nodes(ast.ImportFrom, ast.Attribute, ast.Name):
        if isinstance(node, ast.ImportFrom) and _imports_child_owner(node):
            return True
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in namespaces:
            parent = context.parents.get(node)
            if not isinstance(parent, ast.Attribute) or parent.value is not node or parent.attr == "__dict__":
                return True
        elif isinstance(node, ast.Attribute) and _child_owner_member(node, namespaces):
            return True
    return False


def _imports_child_owner(node: ast.ImportFrom) -> bool:
    return (node.module == "os" and any(alias.name in _GLOBAL_REAPERS for alias in node.names)) or (
        node.module == "signal" and any(alias.name == "SIGCHLD" for alias in node.names)
    )


def _unreaped_kill(
    context: PythonFileContext, provenance: ResourceProvenance, handler: ast.ExceptHandler
) -> ast.Call | None:
    if handler.type is None or not provenance.imported(handler.type, "subprocess.TimeoutExpired"):
        return None
    last = handler.body[-1]
    if not isinstance(last, ast.Expr) or not isinstance(last.value, ast.Call):
        return None
    call = last.value
    receiver = _method_receiver(call, frozenset({"kill"}))
    scope = provenance.scope(call)
    if receiver is None or call.args or call.keywords or receiver.id in provenance.mutated:
        return None
    nodes = provenance.bindings.get(scope, {}).get(receiver.id, ())
    owner = context.parents.get(handler)
    if (
        provenance.dynamic_namespace
        or not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
        or not _owned_process(provenance, nodes)
        or not isinstance(owner, ast.Try)
        or not any(_waits(provenance, statement, receiver.id) for statement in owner.body)
    ):
        return None
    reads = [read for read in provenance.reads.get(receiver.id, ()) if _bindings(provenance, read) is nodes]
    if not all(_borrowed_read(provenance, read, owner=True) for read in reads) or any(
        read.lineno > call.lineno and _reap_attribute(provenance, read) for read in reads
    ):
        return None
    return call


def _bindings(provenance: ResourceProvenance, read: ast.Name) -> tuple[ast.AST, ...]:
    scope = provenance.scope(read)
    while scope is not None:
        if nodes := provenance.bindings.get(scope, {}).get(read.id):
            return nodes
        scope = provenance.scope(scope)
    return ()


def _owned_process(provenance: ResourceProvenance, nodes: tuple[ast.AST, ...]) -> bool:
    sources = [_process_source(provenance, node) for node in nodes]
    return bool(sources) and None not in sources and any(sources)


def _process_source(provenance: ResourceProvenance, node: ast.AST) -> bool | None:
    match provenance.parents.get(node):
        case ast.For(target=target, iter=ast.Name(id=name) as source) if target is node:
            declared = provenance.binding(name, source)
            statement = provenance.parents.get(declared) if declared is not None else None
            if isinstance(statement, ast.AnnAssign) and _process_list(provenance, statement.annotation):
                return True
            return None
        case ast.Assign(targets=[_], value=value) | ast.AnnAssign(value=ast.expr() as value):
            return _process_value(provenance, value)
        case _:
            return None


def _process_value(provenance: ResourceProvenance, value: ast.expr) -> bool | None:
    match value:
        case ast.Constant(value=None):
            return False
        case ast.Call(func=func) if provenance.imported(func, "subprocess.Popen") or _process_factory(
            provenance, value
        ):
            return True
        case _:
            return None


def _process_factory(provenance: ResourceProvenance, call: ast.Call) -> bool:
    factory = provenance.binding(call.func.id, call) if isinstance(call.func, ast.Name) else None
    if not isinstance(factory, ast.FunctionDef) or factory.returns is None or factory.decorator_list:
        return False
    return (
        isinstance(provenance.parents.get(factory), ast.Module)
        and factory.name not in provenance.mutated
        and _process_type(provenance, factory.returns)
    )


def _process_type(provenance: ResourceProvenance, annotation: ast.expr) -> bool:
    match annotation:
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            sides = (left, right)
            return any(_process_type(provenance, side) for side in sides) and all(
                _is_none(side) or _process_type(provenance, side) for side in sides
            )
        case ast.Subscript(value=outer, slice=inner) if _typing(provenance, outer, "Optional"):
            return _process_type(provenance, inner)
        case ast.Subscript(value=outer):
            return provenance.imported(outer, "subprocess.Popen")
        case _:
            return provenance.imported(annotation, "subprocess.Popen")


def _process_list(provenance: ResourceProvenance, annotation: ast.expr) -> bool:
    match annotation:
        case ast.Subscript(value=outer, slice=inner) if _typing(provenance, outer, "Final"):
            return _process_list(provenance, inner)
        case ast.Subscript(value=container, slice=ast.Tuple(elts=[item, ast.Constant()]) | item):
            return _sequence(provenance, container) and _process_type(provenance, item)
        case _:
            return False


def _sequence(provenance: ResourceProvenance, container: ast.expr) -> bool:
    match container:
        case ast.Name(id="list" | "tuple" as name):
            return provenance.binding(name, container) is None
        case _:
            return (
                _typing(provenance, container, "Sequence")
                or _qualified(provenance, container) == "collections.abc.Sequence"
            )


def _typing(provenance: ResourceProvenance, node: ast.expr, name: str) -> bool:
    return _qualified(provenance, node) in {f"typing.{name}", f"typing_extensions.{name}"}


def _qualified(provenance: ResourceProvenance, node: ast.expr) -> str | None:
    return provenance.context.imports.resolved_qualified_name(node)


def _is_none(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value is None


def _waits(provenance: ResourceProvenance, statement: ast.stmt, name: str) -> bool:
    value = statement.value if isinstance(statement, ast.Expr | ast.Assign | ast.AnnAssign) else None
    call = value.value if isinstance(value, ast.Await) else value
    if not isinstance(call, ast.Call):
        return False
    receiver = _method_receiver(call, _WAIT_METHODS)
    return (receiver is not None and receiver.id == name) or any(
        isinstance(arg, ast.Attribute)
        and isinstance(arg.value, ast.Name)
        and arg.value.id == name
        and _threaded_wait(provenance, arg)
        for arg in call.args
    )


def _threaded_wait(provenance: ResourceProvenance, attribute: ast.Attribute) -> bool:
    call = provenance.parents.get(attribute)
    if attribute.attr not in _WAIT_METHODS or not isinstance(call, ast.Call):
        return False
    if call.args[:1] == [attribute]:
        return _qualified(provenance, call.func) == "asyncio.to_thread"
    return (
        call.args[1:2] == [attribute] and isinstance(call.func, ast.Attribute) and call.func.attr == "run_in_executor"
    )


def _reap_attribute(provenance: ResourceProvenance, read: ast.Name) -> bool:
    parent = provenance.parents.get(read)
    return isinstance(parent, ast.Attribute) and parent.attr in _REAP_METHODS


def _borrowed_read(provenance: ResourceProvenance, read: ast.Name, *, owner: bool) -> bool:
    match provenance.parents.get(read):
        case ast.Attribute(attr=attr, ctx=ast.Load()) as attribute if attr not in _BOUND_SETTERS:
            call = provenance.parents.get(attribute)
            called = isinstance(call, ast.Call) and call.func is attribute
            return called or _threaded_wait(provenance, attribute) or (not owner and attr not in _REAP_METHODS)
        case ast.Attribute():
            return False
        case ast.Call() as call if owner:
            return _borrowing_call(provenance, call, read)
        case _:
            return _truth_test(provenance, read)


def _truth_test(provenance: ResourceProvenance, node: ast.expr) -> bool:
    match provenance.parents.get(node):
        case ast.If(test=test) | ast.While(test=test) | ast.IfExp(test=test) | ast.Assert(test=test):
            return test is node
        case ast.BoolOp() as operation:
            return _truth_test(provenance, operation)
        case ast.UnaryOp(op=ast.Not()):
            return True
        case ast.Compare(left=left, ops=ops, comparators=comparators):
            return all(isinstance(op, ast.Is | ast.IsNot) for op in ops) and all(
                _is_none(item) for item in (left, *comparators) if item is not node
            )
        case _:
            return False


def _borrowing_call(provenance: ResourceProvenance, call: ast.Call, read: ast.Name) -> bool:
    function = provenance.binding(call.func.id, call) if isinstance(call.func, ast.Name) else None
    if not isinstance(function, ast.FunctionDef) or function.decorator_list or read not in call.args:
        return False
    parameters = [*function.args.posonlyargs, *function.args.args]
    index = call.args.index(read)
    if (
        not isinstance(provenance.parents.get(function), ast.Module)
        or index >= len(parameters)
        or any(isinstance(arg, ast.Starred) for arg in call.args[:index])
    ):
        return False
    parameter = parameters[index]
    return provenance.binding(parameter.arg, parameter) is parameter and all(
        _borrowed_read(provenance, inner, owner=False) for inner in provenance.binding_reads(parameter.arg, parameter)
    )
