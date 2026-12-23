from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sarj_python_lint.rule_base import Diagnostic, Severity
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name as reference_name
from sarj_python_lint.rules._exception_classes import exception_class_facts, plain_body


if TYPE_CHECKING:
    from collections.abc import Callable, Sequence, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._exception_classes import ExceptionClassFacts

type RejectionBranch = Callable[[list[ast.stmt], ast.Raise, PythonFileContext], bool]

CODE = "SARJ542"
_CONSTRUCTORS = frozenset({"__init__", "__post_init__"})
_REJECTIONS = ("ValueError", "TypeError")
_UNEXPECTED_FAILURES = frozenset({"RuntimeError", "AssertionError", "SystemError", "NotImplementedError"})
_PURE_BUILTINS = frozenset({"len", "set", "frozenset", "tuple", "list", "sorted", "any", "all", "sum", "min", "max"})
_HTTP_EXCEPTIONS = frozenset(
    {"fastapi.HTTPException", "fastapi.exceptions.HTTPException", "starlette.exceptions.HTTPException"}
)
_RESPONSE_KEYWORDS = frozenset({"status_code", "detail"})
_MIN_OUTCOMES = 2
_MAX_RESPONSE_ARGUMENTS = 2
_HTTP_ERRORS = range(400, 600)


@dataclass(frozen=True, slots=True)
class _ConstructorGuard:
    guard: ast.If
    constructor: ast.FunctionDef
    owner: ast.ClassDef


def constructor_argument_rejections(context: PythonFileContext, rejection_branch: RejectionBranch) -> list[Diagnostic]:
    findings: list[Diagnostic] = []
    for raised in context.nodes(ast.Raise):
        found = _constructor_guard(raised, context, rejection_branch)
        if found is None:
            continue
        inputs = _constructor_inputs(found)
        hint = None if inputs is None else _guard_hint(inputs, found)
        if hint is None or _suppressed(raised, context):
            continue
        findings.append(
            Diagnostic(
                context.path,
                raised.lineno,
                raised.col_offset + 1,
                CODE,
                f"`{found.owner.name}.{found.constructor.name}` rejects an argument its parameter types admit; "
                f"{hint} so callers cannot build the invalid state and this raise disappears. "
                "Keep a run-time check only where untyped input is parsed.",
                severity=Severity.ERROR,
            )
        )
    return findings


def unhandled_exception_classes(context: PythonFileContext, reported: set[int]) -> list[Diagnostic]:
    if context.tree is None or context.session.project is None:
        return []
    classes = [node for node in context.tree.body if isinstance(node, ast.ClassDef)]
    if not classes:
        return []
    facts = exception_class_facts(context)
    findings: list[Diagnostic] = []
    for node in classes:
        if not _unnamed_candidate(node, facts, context, reported):
            continue
        handled = [base for base in facts.ancestors(node.name) if facts.is_named(base)]
        message = _unnamed_message(node, handled)
        if message is not None:
            findings.append(
                Diagnostic(context.path, node.lineno, node.col_offset + 1, CODE, message, severity=Severity.ERROR)
            )
    return findings


def framework_mapped_outcomes(context: PythonFileContext, reported: AbstractSet[int]) -> list[Diagnostic]:
    if context.tree is None or context.session.project is None:
        return []
    classes = [node for node in context.tree.body if isinstance(node, ast.ClassDef)]
    if not classes:
        return []
    facts = exception_class_facts(context)
    return [
        Diagnostic(
            context.path,
            node.lineno,
            node.col_offset + 1,
            CODE,
            f"`{node.name}` is raised by a guard and a framework exception handler turns it into a response, so it "
            "is an expected outcome. Return it as the failure variant of a `Result[T, E]` (`Success | Failure`) and "
            "map that variant to the response at the route instead of raising it.",
            severity=Severity.WARNING,
        )
        for node in classes
        if (known := facts.exception_class(node.name)) is not None
        and known.node is node
        and node.lineno not in reported
        and not _unexpected_failure(node.name, facts)
        and facts.is_framework_mapped(node.name)
        and facts.is_guard_raised(node.name)
        and not context.suppressions.is_suppressed(node.lineno, CODE)
    ]


def _unexpected_failure(name: str, facts: ExceptionClassFacts) -> bool:
    return any(
        base in _UNEXPECTED_FAILURES
        for owner in (name, *facts.ancestors(name))
        for known in facts.class_definitions(owner)
        for base in known.bases
    )


def translated_outcome_classes(context: PythonFileContext, reported: AbstractSet[int]) -> list[Diagnostic]:
    if "services" in context.path.parts[:-1]:
        return []
    findings: list[Diagnostic] = []
    facts: ExceptionClassFacts | None = None
    for attempt in context.nodes(ast.Try):
        if len(attempt.handlers) < _MIN_OUTCOMES or attempt.lineno in reported:
            continue
        facts = facts or exception_class_facts(context)
        outcomes = _translated_outcomes(attempt, facts, context)
        if len(set(outcomes.values())) < _MIN_OUTCOMES or context.suppressions.is_suppressed(attempt.lineno, CODE):
            continue
        findings.append(
            Diagnostic(
                context.path,
                attempt.lineno,
                attempt.col_offset + 1,
                CODE,
                f"Review the return contract for {', '.join(sorted(outcomes))}: these first-party exception classes "
                "reach this boundary only to become distinct fixed responses. Return one typed failure variant with a "
                "closed reason enum from the service and map each reason to its response here; preserve cancellation "
                "and resource unwinding.",
                severity=Severity.ERROR,
            )
        )
    return findings


def _constructor_guard(
    raised: ast.Raise, context: PythonFileContext, rejection_branch: RejectionBranch
) -> _ConstructorGuard | None:
    target = raised.exc.func if isinstance(raised.exc, ast.Call) else raised.exc
    origins = context.domain_boundaries.origins
    if target is None or not any(
        origins.builtin(target, name, raised) or origins.qualified(target, raised) == f"builtins.{name}"
        for name in _REJECTIONS
    ):
        return None
    match context.parents.get(raised):
        case ast.If(orelse=[]) as guard:
            pass
        case _:
            return None
    match context.parents.get(guard):
        case ast.FunctionDef(name=name, decorator_list=[]) as constructor if name in _CONSTRUCTORS:
            pass
        case _:
            return None
    owner = context.parents.get(constructor)
    if not isinstance(owner, ast.ClassDef) or not rejection_branch(guard.body, raised, context):
        return None
    return _ConstructorGuard(guard, constructor, owner)


def _suppressed(raised: ast.Raise, context: PythonFileContext) -> bool:
    stop = (raised.end_lineno or raised.lineno) + 1
    return any(context.suppressions.is_suppressed(line, CODE) for line in range(raised.lineno, stop))


def _unnamed_candidate(
    node: ast.ClassDef, facts: ExceptionClassFacts, context: PythonFileContext, reported: AbstractSet[int]
) -> bool:
    known = facts.exception_class(node.name)
    if known is None or known.node is not node or node.lineno in reported or node.decorator_list or node.keywords:
        return False
    if facts.is_subclassed(node.name) or facts.is_named(node.name) or facts.is_raised_in_validator(node.name):
        return False
    return not context.suppressions.is_suppressed(node.lineno, CODE)


def _unnamed_message(node: ast.ClassDef, handled: Sequence[str]) -> str | None:
    if not handled:
        return (
            f"No handler, isinstance check or exception mapping names `{node.name}` or its first-party bases, so the "
            "class labels a failure no caller tells apart. Let the underlying failure propagate (or raise a builtin "
            "exception) and delete the class; if a caller must branch on this outcome, return it as a typed result "
            "variant instead."
        )
    if plain_body(node):
        return (
            f"`{node.name}` adds nothing to `{handled[0]}`, and handlers only name `{handled[0]}`. Raise "
            f"`{handled[0]}` directly and delete the subclass, or name `{node.name}` where a caller must tell it apart."
        )
    return None


def _translated_outcomes(attempt: ast.Try, facts: ExceptionClassFacts, context: PythonFileContext) -> dict[str, str]:
    outcomes: dict[str, str] = {}
    for handler in attempt.handlers:
        name = reference_name(handler.type) if handler.type is not None else None
        response = _fixed_response(handler, context)
        if name is not None and response is not None and facts.exception_class(name) is not None:
            outcomes.setdefault(name, response)
    return outcomes


def _fixed_response(handler: ast.ExceptHandler, context: PythonFileContext) -> str | None:
    match handler.body:
        case [ast.Raise(exc=ast.Call() as call, cause=cause) as raised]:
            pass
        case _:
            return None
    if (
        not _translation_cause(cause, handler.name)
        or context.suppressions.is_suppressed(raised.lineno, CODE)
        or context.static_resource_provenance.runtime_import_name(call.func) not in _HTTP_EXCEPTIONS
    ):
        return None
    statuses = [*call.args[:1], *(item.value for item in call.keywords if item.arg == "status_code")]
    details = [*call.args[1:_MAX_RESPONSE_ARGUMENTS], *(item.value for item in call.keywords if item.arg == "detail")]
    if not _static_response(call, statuses, details, handler.name):
        return None
    status = context.fastapi.status_code(statuses[0])
    if status not in _HTTP_ERRORS:
        return None
    return f"{status}:{ast.unparse(details[0]) if details else ''}"


def _translation_cause(cause: ast.expr | None, caught: str | None) -> bool:
    match cause:
        case None | ast.Constant(value=None):
            return True
        case ast.Name(id=name):
            return name == caught
        case _:
            return False


def _static_response(
    call: ast.Call, statuses: Sequence[ast.expr], details: Sequence[ast.expr], caught: str | None
) -> bool:
    return (
        len(statuses) == 1
        and len(call.args) <= _MAX_RESPONSE_ARGUMENTS
        and len(details) <= 1
        and all(item.arg in _RESPONSE_KEYWORDS for item in call.keywords)
        and all(isinstance(detail, ast.Constant | ast.Attribute) and _static_detail(detail) for detail in details)
        and not any(isinstance(node, ast.Name) and node.id == caught for node in walk_ast(call))
    )


def _static_detail(detail: ast.expr) -> bool:
    match detail:
        case ast.Constant(value=str()) | ast.Attribute(value=ast.Name()):
            return True
        case _:
            return False


class _Inputs:
    def __init__(self, found: _ConstructorGuard) -> None:
        arguments = found.constructor.args
        positional = [*arguments.posonlyargs, *arguments.args]
        self.receiver = positional[0].arg
        self.names = {argument.arg for argument in (*positional[1:], *arguments.kwonlyargs)}
        if found.constructor.name == "__post_init__":
            self.names |= {
                f"{self.receiver}.{member.target.id}"
                for member in found.owner.body
                if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name)
            }
        self.locals = {
            node.id
            for node in walk_ast(found.constructor)
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        } | self.names
        self.sources: dict[str, frozenset[str]] = {}

    def collect(self, statement: ast.Assign) -> None:
        if len(statement.targets) != 1 or not self.derived(statement.value):
            self.names -= self.used_names(statement)
            return
        match statement.targets[0]:
            case ast.Name(id=name):
                self.names.add(name)
                self.sources[name] = self._fields(self.used(statement.value), name)
            case ast.Attribute(value=ast.Name(id=base), attr=attribute) if base == self.receiver:
                self.names.add(f"{self.receiver}.{attribute}")
            case _:
                pass

    def used_names(self, statement: ast.stmt) -> set[str]:
        return {name for node in walk_ast(statement) if isinstance(node, ast.expr) for name in self.used(node)}

    def used(self, expression: ast.expr) -> set[str]:
        return {key for node in walk_ast(expression) if (key := self._key(node)) is not None and key in self.names}

    def single_input_test(self, test: ast.expr) -> bool:
        return self.derived(test) and len(self.weights(self.used(test))) == 1

    def weights(self, keys: AbstractSet[str]) -> set[str]:
        return {weight for key in keys for weight in self.sources.get(key, {key})}

    def _fields(self, keys: set[str], name: str) -> frozenset[str]:
        weights = self.weights(keys)
        fields = {weight for weight in weights if weight.startswith(f"{self.receiver}.")}
        return frozenset(fields | ({name} if weights - fields else set()))

    def derived(self, expression: ast.expr) -> bool:
        bound = _comprehension_names(expression)
        receivers = {
            id(node.value)
            for node in walk_ast(expression)
            if isinstance(node, ast.Attribute) and self._key(node) in self.names
        }
        return all(self._pure(node, bound, receivers) for node in walk_ast(expression))

    def _pure(self, node: ast.AST, bound: set[str], receivers: AbstractSet[int]) -> bool:
        match node:
            case ast.Await() | ast.Lambda() | ast.NamedExpr() | ast.Yield() | ast.YieldFrom():
                return False
            case ast.Name(id=name) if name == self.receiver:
                return id(node) in receivers
            case ast.Name(id=name):
                return name not in self.locals or name in self.names or name in bound
            case ast.Call(func=ast.Name(id=name)):
                return name in _PURE_BUILTINS
            case ast.Call(func=ast.Attribute(value=value)):
                return bool(self.used(value) or bound & _names(value))
            case _:
                return True

    def _key(self, node: ast.AST) -> str | None:
        match node:
            case ast.Name(id=name):
                return name
            case ast.Attribute(value=ast.Name(id=base), attr=attribute):
                return f"{base}.{attribute}"
            case _:
                return None


def _constructor_inputs(found: _ConstructorGuard) -> _Inputs | None:
    arguments = found.constructor.args
    if not [*arguments.posonlyargs, *arguments.args] or arguments.vararg is not None or arguments.kwarg is not None:
        return None
    inputs = _Inputs(found)
    for statement in found.constructor.body:
        if statement is found.guard:
            return inputs if inputs.names else None
        if isinstance(statement, ast.Assign):
            inputs.collect(statement)
        elif not (_super_call(statement) or _raise_guard(statement)):
            inputs.names -= inputs.used_names(statement)
    return None


def _guard_hint(inputs: _Inputs, found: _ConstructorGuard) -> str | None:
    test = found.guard.test
    if isinstance(test, ast.NamedExpr):
        if not _guard_local(test.target.id, found):
            return None
        test = test.value
    if _uncovered_keys(inputs, test):
        return "pair each element with its counterpart (one sequence of records, or a mapping keyed by the same field),"
    return _hint(test) if inputs.single_input_test(test) else None


def _guard_local(name: str, found: _ConstructorGuard) -> bool:
    inside = {id(node) for node in walk_ast(found.guard)}
    return not any(
        isinstance(node, ast.Name) and node.id == name and id(node) not in inside
        for node in walk_ast(found.constructor)
    )


def _uncovered_keys(inputs: _Inputs, test: ast.expr) -> bool:
    match test:
        case ast.ListComp(
            elt=element,
            generators=[
                ast.comprehension(
                    target=ast.Name(id=item),
                    iter=source,
                    ifs=[ast.Compare(left=key, ops=[ast.NotIn()], comparators=[counterpart])],
                    is_async=0,
                )
            ],
        ):
            pass
        case _:
            return False
    sources = [inputs.used(source), inputs.used(counterpart)]
    return (
        all(len(keys) == 1 and len(inputs.weights(keys)) == 1 for keys in sources)
        and inputs.weights(sources[0]) != inputs.weights(sources[1])
        and all(_names(part) == {item} and _attribute_path(part) for part in (element, key))
    )


def _attribute_path(expression: ast.expr) -> bool:
    match expression:
        case ast.Name():
            return True
        case ast.Attribute(value=value):
            return _attribute_path(value)
        case _:
            return False


def _raise_guard(statement: ast.stmt) -> bool:
    match statement:
        case ast.If(body=[*prefix, ast.Raise()], orelse=[]):
            return all(isinstance(item, ast.Assign) and isinstance(item.targets[0], ast.Name) for item in prefix)
        case _:
            return False


def _super_call(statement: ast.stmt) -> bool:
    match statement:
        case ast.Expr(value=ast.Call(func=ast.Attribute(value=ast.Call(func=ast.Name(id="super"))))):
            return True
        case _:
            return False


def _comprehension_names(expression: ast.expr) -> set[str]:
    return {
        target.id
        for node in walk_ast(expression)
        if isinstance(node, ast.comprehension)
        for target in walk_ast(node.target)
        if isinstance(target, ast.Name)
    }


def _names(expression: ast.expr) -> set[str]:
    return {node.id for node in walk_ast(expression) if isinstance(node, ast.Name)}


def _hint(test: ast.expr) -> str:
    source = ast.unparse(test)
    if "len(set(" in source or ".isdisjoint(" in source:
        return "key the argument by the field that must be unique (a mapping) or take a frozenset,"
    match test:
        case (
            ast.UnaryOp(op=ast.Not(), operand=ast.Name() | ast.Attribute())
            | ast.Compare(left=ast.Call(func=ast.Name(id="len")), comparators=[ast.Constant(value=0 | 1)])
        ):
            return "require a non-empty value in the signature, such as a `(first, *rest)` pair or a non-empty tuple shape,"
        case _:
            return "give the parameter a type that carries the constraint (Literal, StrEnum, a constrained or NewType alias),"
