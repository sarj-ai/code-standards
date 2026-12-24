from __future__ import annotations

import ast
import builtins
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._logging import LOG_METHODS, is_logger_expr
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity
    from sarj_python_lint.rules._imports import ImportIndex


_PYDANTIC: Final = frozenset({"pydantic", "pydantic_core"})
_VALIDATION_METHODS: Final = frozenset(
    {
        "model_validate",
        "model_validate_json",
        "model_validate_strings",
        "validate_python",
        "validate_json",
        "validate_strings",
    }
)
_MODEL_VALIDATORS: Final = frozenset({"model_validate", "model_validate_json", "model_validate_strings"})
_NON_MESSAGE_KEYWORDS: Final = frozenset({"exc_info", "stack_info", "stacklevel"})
_BUILTINS: Final = frozenset(dir(builtins))
_REJECTED_VALUE_KEYS: Final = frozenset({"input", "ctx"})
_ERROR_LIST_OPTIONS: Final = frozenset({"include_url", "include_context", "include_input"})
_SCOPES: Final = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_MESSAGE = (
    "This log call renders the Pydantic validation error `{name}`, whose text or error list repeats the rejected "
    "input values. Log `{name}.error_count()` or selected fields such as each error's `loc` and `type` instead."
)
_TRACEBACK_MESSAGE = (
    "This `logger.exception` call attaches the active Pydantic validation error, whose traceback text repeats the "
    "rejected input values. Log without the traceback, recording `error_count()` or each error's `loc` and `type`."
)
_DEFERRED: Final = (*_SCOPES, ast.GeneratorExp, ast.Try, ast.TryStar)
_WEBHOOK_PATH = "app/cart_webhook.py"
_WEBHOOK_EXAMPLE = """\
from loguru import logger
from pydantic import BaseModel, ValidationError


class CartEvent(BaseModel):
    cart_id: int


def parse_cart(payload: dict[str, object], merchant_id: int) -> CartEvent | None:
    try:
        return CartEvent.model_validate(payload)
    except ValidationError as exc:
        logger.warning("Invalid cart event", merchant_id=merchant_id, {detail})
        return None
"""


@final
class NoValidationErrorTextInLog(Rule):
    id = "no-validation-error-text-in-log"
    code = "SARJ617"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Do not log the text of a Pydantic validation error, which repeats the rejected input.",
        rationale=(
            "A Pydantic v2 ValidationError renders every failing value as `input_value=...`, and `errors()` returns "
            "each input unless `include_input=False` is passed. Logging the error therefore copies the rejected "
            "payload, settings or model output into log storage, which has broader readership and longer retention "
            "than the input. Rejected input is exactly the data nobody has vetted, including credentials and personal "
            "data."
        ),
        remediation=(
            "Log `exc.error_count()` or selected fields such as each error's `loc` and `type`. "
            "`errors(include_input=False)` still carries custom messages and context that can repeat the value, "
            "and `hide_input_in_errors=True` hides the input only from the error text, not from `errors()`. Setting it on "
            "the validated model is enough for a log call that only attaches the traceback."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Checks `except` handlers that bind a `ValidationError` imported from pydantic or pydantic_core, alone or "
                "in a tuple, whose `try` body visibly validates: a native validation method such as `model_validate` or "
                "`validate_python`, or a call to a capitalized class name. For an ordinary handler that catches only "
                "ValidationError, a direct `errors()` log field with input enabled also warns when validation is delegated. "
                "A direct `str()` or `repr()` log field warns when the `try` body calls a plain function or a `self` method "
                "that may validate, or yields to the body of a `with` block, also when the handler catches other exceptions."
            ),
            (
                "Reports recognized logger calls whose arguments, or `bind()` fields, render the bound error: the name "
                "itself, `str()`, `repr()`, an f-string, `%`, `.format()` or `.join()`, a container or slice of these, "
                "`json()`, or a whole `errors()` list or entry with any arguments, followed through simple local "
                "assignments and loops in the handler. Selecting fields from `errors()` is accepted, except `input` "
                "and `ctx`, which hold the rejected value."
            ),
            (
                "Errors require an ordinary handler for Pydantic ValidationError alone, with an unrebound exception "
                "binding. A direct call on the imported Loguru logger must pass a literal message and a named field "
                "containing direct str/repr or an errors() list with input enabled. An attached traceback is an error when "
                "the `try` body validates a direct BaseModel subclass of the same file that sets no config. Other detected forms warn."
            ),
            (
                "A direct `exception()` call on the imported Loguru logger also warns in an ordinary handler for "
                "ValidationError alone, bound or not, after visible or delegated validation, because the attached traceback "
                "repeats the error text. Calls inside a nested `try` statement, function, lambda or generator are not reported."
            ),
            (
                "An `except ValueError` handler is checked like one for ValidationError, which subclasses it, and only warns. "
                "Its `try` body must call `model_validate`, `model_validate_json` or `model_validate_strings`, and no earlier "
                "handler may catch ValidationError."
            ),
            (
                "A log call that also passes the whole input of a native validation method is accepted as deliberate "
                "input logging. In files that mention `hide_input_in_errors`, only `errors()` and `json()` are reported, "
                "because that setting hides the input from the error text alone. Other tracebacks such as `exc_info` or "
                "`opt(exception=...)`, raised exceptions, HTTP responses and interprocedural flows are not checked. "
                "Pydantic v1 errors do not render input. Tests and generated files are excluded."
            ),
        ),
        examples={
            "logs-cart-validation-text": RuleExample(
                title="A rejected cart payload reaches the structured log",
                outcome=ExampleOutcome.MATCH,
                files={_WEBHOOK_PATH: _WEBHOOK_EXAMPLE.format(detail="error=str(exc)")},
                focus_path=_WEBHOOK_PATH,
                expected_count=1,
                public=True,
                scenario="cart-validation",
            ),
            "logs-cart-validation-count": RuleExample(
                title="The cart log keeps the validation count",
                outcome=ExampleOutcome.NO_MATCH,
                files={_WEBHOOK_PATH: _WEBHOOK_EXAMPLE.format(detail="error_count=exc.error_count()")},
                focus_path=_WEBHOOK_PATH,
                expected_count=0,
                public=True,
                scenario="cart-validation",
            ),
            "logs-error-text": RuleExample(
                title="A rejected payload reaches the log through the error text",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/webhooks.py": "import logging\n\nfrom pydantic import BaseModel, ValidationError\n\n"
                    "logger = logging.getLogger(__name__)\n\n\n"
                    "class Event(BaseModel):\n    customer_email: str\n\n\n"
                    "def parse(payload: dict[str, object]) -> Event | None:\n"
                    "    try:\n        return Event.model_validate(payload)\n"
                    "    except ValidationError as exc:\n"
                    "        logger.warning('invalid event: %s', exc)\n        return None\n"
                },
                focus_path="app/webhooks.py",
                expected_count=1,
                public=True,
            ),
            "logs-error-locations": RuleExample(
                title="The log keeps the failing locations without the input",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/webhooks.py": "import logging\n\nfrom pydantic import BaseModel, ValidationError\n\n"
                    "logger = logging.getLogger(__name__)\n\n\n"
                    "class Event(BaseModel):\n    customer_email: str\n\n\n"
                    "def parse(payload: dict[str, object]) -> Event | None:\n"
                    "    try:\n        return Event.model_validate(payload)\n"
                    "    except ValidationError as exc:\n"
                    "        logger.warning('invalid event: %s', [error['loc'] for error in exc.errors()])\n"
                    "        return None\n"
                },
                focus_path="app/webhooks.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            not any(name in context.symbol_source for name in ("ValidationError", "ValueError"))
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        imports = context.imports
        hides_text = "hide_input_in_errors" in context.source
        findings: list[Diagnostic] = []
        for handler in context.nodes(ast.ExceptHandler):
            attempt = context.parents.get(handler)
            if not isinstance(attempt, (ast.Try, ast.TryStar)) or not (
                _catches_validation_error(handler.type, imports) or _catches_model_rejection(attempt, handler, imports)
            ):
                continue
            findings.extend(
                diagnostic
                for diagnostic in _handler_diagnostics(context, attempt, handler, self.code, hides_text=hides_text)
                if not context.suppressions.is_suppressed(diagnostic.line, self.code)
            )
        return sorted(findings, key=lambda item: (item.line, item.col))


def _handler_diagnostics(
    context: PythonFileContext,
    attempt: ast.Try | ast.TryStar,
    handler: ast.ExceptHandler,
    code: str,
    *,
    hides_text: bool,
) -> Iterator[Diagnostic]:
    if (inputs := _validated_inputs(attempt.body)) is None:
        yield from _delegated_diagnostics(context, attempt, handler, code, hides_text=hides_text)
        return
    reported: set[ast.Call] = set()
    name = handler.name
    if name is not None:
        message = _MESSAGE.format(name=name)
        for call in _leaking_log_calls(handler, name, inputs, context.imports, hides_text=hides_text):
            reported.add(call)
            severity = _log_call_severity(context, handler, call, name, hides_text=hides_text)
            yield Diagnostic(context.path, call.lineno, call.col_offset + 1, code, message, severity=severity)
    if not hides_text and isinstance(attempt, ast.Try):
        severity = (
            Severity.ERROR
            if _catches_validation_error(handler.type, context.imports) and _validates_local_model(context, attempt)
            else Severity.WARNING
        )
        yield from _traceback_diagnostics(context, handler, code, inputs, reported, severity=severity)


def _delegated_diagnostics(
    context: PythonFileContext,
    attempt: ast.Try | ast.TryStar,
    handler: ast.ExceptHandler,
    code: str,
    *,
    hides_text: bool,
) -> Iterator[Diagnostic]:
    if not isinstance(attempt, ast.Try):
        return
    renders_text = not hides_text and _runs_local_code(attempt.body, context.imports)
    reported: set[ast.Call] = set()
    name = handler.name
    if name is not None:
        message = _MESSAGE.format(name=name)
        for call in _delegated_error_logs(context, handler, name, renders_text=renders_text):
            reported.add(call)
            yield Diagnostic(context.path, call.lineno, call.col_offset + 1, code, message, severity=Severity.WARNING)
    if renders_text:
        yield from _traceback_diagnostics(context, handler, code, frozenset(), reported, severity=Severity.WARNING)


def _traceback_diagnostics(
    context: PythonFileContext,
    handler: ast.ExceptHandler,
    code: str,
    inputs: frozenset[str],
    reported: Collection[ast.Call],
    *,
    severity: DiagnosticSeverity,
) -> Iterator[Diagnostic]:
    if not isinstance(handler.type, ast.Name | ast.Attribute):
        return
    for call in _traceback_logs(handler, inputs, context.imports):
        if call not in reported:
            yield Diagnostic(
                context.path,
                call.lineno,
                call.col_offset + 1,
                code,
                _TRACEBACK_MESSAGE,
                severity=severity,
            )


def _traceback_logs(handler: ast.ExceptHandler, inputs: frozenset[str], imports: ImportIndex) -> Iterator[ast.Call]:
    pending: list[ast.AST] = [handler]
    while pending:
        node = pending.pop()
        match node:
            case ast.Call(func=ast.Attribute(value=receiver, attr="exception"), args=arguments, keywords=keywords) if (
                imports.resolved_qualified_name(receiver) == "loguru.logger"
                and not any(
                    ast.dump(argument) in inputs for argument in [*arguments, *(field.value for field in keywords)]
                )
            ):
                yield node
            case _:
                pass
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, _DEFERRED)]))


def _log_call_severity(
    context: PythonFileContext, handler: ast.ExceptHandler, call: ast.Call, name: str, *, hides_text: bool
) -> DiagnosticSeverity:
    if (
        not isinstance(context.parents.get(handler), ast.Try)
        or isinstance(handler.type, ast.Tuple)
        or not _catches_validation_error(handler.type, context.imports)
    ):
        return Severity.WARNING
    match call:
        case ast.Call(func=ast.Attribute(value=receiver, attr=method), args=[ast.Constant(value=str())]) if (
            method not in {"fatal", "log", "warn"}
            and context.imports.resolved_qualified_name(receiver) == "loguru.logger"
        ):
            if any(
                field.arg is not None
                and field.arg not in _NON_MESSAGE_KEYWORDS
                and _renders_unredacted_error(field.value, name, context.imports, hides_text=hides_text)
                for field in call.keywords
            ) and context.runtime_bindings.lookup(context.binding_inventory.scope(call), name) == (handler,):
                return Severity.ERROR
        case _:
            pass
    return Severity.WARNING


def _renders_unredacted_error(node: ast.expr, name: str, imports: ImportIndex, *, hides_text: bool) -> bool:
    return _unredacted_error_list(node, name) or (not hides_text and _is_error_text(node, name, imports))


def _is_error_text(node: ast.expr, name: str, imports: ImportIndex) -> bool:
    match node:
        case ast.Call(func=ast.Name(id="str" | "repr" as builtin), args=[ast.Name(id=local)], keywords=[]):
            return local == name and imports.builtin_is_unshadowed(builtin)
        case _:
            return False


def _unredacted_error_list(node: ast.expr, name: str) -> bool:
    match node:
        case ast.Call(func=ast.Attribute(value=ast.Name(id=local), attr="errors"), args=[], keywords=options):
            return local == name and all(
                option.arg in _ERROR_LIST_OPTIONS
                and isinstance(option.value, ast.Constant)
                and type(option.value.value) is bool
                and (option.arg != "include_input" or option.value.value is True)
                for option in options
            )
        case _:
            return False


def _catches_validation_error(node: ast.expr | None, imports: ImportIndex) -> bool:
    match node:
        case ast.Tuple(elts=elements):
            return any(_catches_validation_error(element, imports) for element in elements)
        case ast.Name() | ast.Attribute():
            return imports.resolves(node, sources=_PYDANTIC, symbol="ValidationError")
        case _:
            return False


def _catches_model_rejection(attempt: ast.Try | ast.TryStar, handler: ast.ExceptHandler, imports: ImportIndex) -> bool:
    match handler.type:
        case ast.Name(id="ValueError") if imports.builtin_is_unshadowed("ValueError"):
            earlier = attempt.handlers[: attempt.handlers.index(handler)]
            return any(_model_validators(attempt.body)) and not any(
                _catches_validation_error(other.type, imports) for other in earlier
            )
        case _:
            return False


def _model_validators(body: Sequence[ast.stmt]) -> Iterator[ast.expr]:
    direct = [statement for statement in body if not isinstance(statement, _DEFERRED)]
    for node in _scope_walk(direct, stop=_DEFERRED):
        match node:
            case ast.Call(func=ast.Attribute(value=model, attr=method)) if method in _MODEL_VALIDATORS:
                yield model
            case _:
                pass


def _validates_local_model(context: PythonFileContext, attempt: ast.Try) -> bool:
    for model in _model_validators(attempt.body):
        if not isinstance(model, ast.Name):
            continue
        match context.runtime_bindings.lookup(context.binding_inventory.scope(model), model.id):
            case (ast.ClassDef(bases=[base], keywords=[], decorator_list=[], body=members),) if (
                context.imports.resolves(base, sources=_PYDANTIC, symbol="BaseModel")
                and not any(_configures_model(member) for member in members)
            ):
                return True
            case _:
                pass
    return False


def _configures_model(member: ast.stmt) -> bool:
    return any(
        (isinstance(node, ast.Name) and node.id == "model_config")
        or (isinstance(node, ast.alias) and (node.asname or node.name) in {"model_config", "*"})
        or (isinstance(node, ast.ClassDef) and node.name == "Config")
        for node in walk_ast(member)
    )


def _scope_walk(statements: Sequence[ast.stmt], *, stop: tuple[type[ast.AST], ...] = _SCOPES) -> Iterator[ast.AST]:
    pending: list[ast.AST] = list(reversed(statements))
    while pending:
        node = pending.pop()
        yield node
        pending.extend(reversed([child for child in child_nodes(node) if not isinstance(child, stop)]))


def _validated_inputs(body: Sequence[ast.stmt]) -> frozenset[str] | None:
    validates = False
    inputs: set[str] = set()
    for node in _scope_walk(body):
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Attribute(attr=method) if method in _VALIDATION_METHODS:
                validates = True
                if node.args:
                    inputs.add(ast.dump(node.args[0]))
            case ast.Name(id=callee) | ast.Attribute(attr=callee) if callee[:1].isupper():
                validates = True
            case _:
                pass
    return frozenset(inputs) if validates else None


def _runs_local_code(body: Sequence[ast.stmt], imports: ImportIndex) -> bool:
    for node in _scope_walk(body):
        match node:
            case ast.Call(func=ast.Name(id=callee)) if callee not in _BUILTINS or not imports.builtin_is_unshadowed(
                callee
            ):
                return True
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self" | "cls"))) | ast.Yield():
                return True
            case _:
                pass
    return False


def _leaking_log_calls(
    handler: ast.ExceptHandler, name: str, inputs: frozenset[str], imports: ImportIndex, *, hides_text: bool
) -> Iterator[ast.Call]:
    tainted: set[str] = set() if hides_text else {name}
    for node in _scope_walk(handler.body):
        match node:
            case ast.Assign(targets=[ast.Name(id=alias)], value=value) if _renders(value, tainted, name, imports):
                tainted.add(alias)
            case ast.For(target=ast.Name(id=entry), iter=entries) if _renders(entries, tainted, name, imports):
                tainted.add(entry)
            case ast.Call(func=ast.Attribute(value=receiver, attr=method)) if method in LOG_METHODS and is_logger_expr(
                receiver
            ):
                if _log_call_renders_error(node, tainted, name, inputs, imports):
                    yield node
            case _:
                pass


def _delegated_error_logs(
    context: PythonFileContext, handler: ast.ExceptHandler, name: str, *, renders_text: bool
) -> Iterator[ast.Call]:
    catches_only_validation = isinstance(handler.type, ast.Name | ast.Attribute)
    for node in _scope_walk(handler.body):
        match node:
            case ast.Call(func=ast.Attribute(value=receiver, attr=method), keywords=fields) if (
                method in LOG_METHODS
                and is_logger_expr(receiver)
                and any(
                    field.arg is not None
                    and field.arg not in _NON_MESSAGE_KEYWORDS
                    and (
                        (catches_only_validation and _unredacted_error_list(field.value, name))
                        or (renders_text and _is_error_text(field.value, name, context.imports))
                    )
                    for field in fields
                )
                and _binds_current_exception(context, handler, node, name)
            ):
                yield node
            case _:
                pass


def _binds_current_exception(context: PythonFileContext, handler: ast.ExceptHandler, call: ast.Call, name: str) -> bool:
    bindings = context.runtime_bindings.lookup(context.binding_inventory.scope(call), name)
    if bindings is None or handler not in bindings:
        return False
    attempt = context.parents.get(handler)
    return all(
        isinstance(binding, ast.ExceptHandler) and context.parents.get(binding) is attempt for binding in bindings
    )


def _log_call_renders_error(
    call: ast.Call, tainted: set[str], name: str, inputs: frozenset[str], imports: ImportIndex
) -> bool:
    message_keywords = [keyword.value for keyword in call.keywords if keyword.arg not in _NON_MESSAGE_KEYWORDS]
    arguments = [*call.args, *message_keywords, *_bound_fields(call.func)]
    if any(ast.dump(argument) in inputs for argument in arguments):
        return False
    return any(_renders(argument, tainted, name, imports) for argument in arguments)


def _bound_fields(func: ast.expr) -> Iterator[ast.expr]:
    match func:
        case ast.Attribute(value=ast.Call(func=ast.Attribute(attr=method) as inner, keywords=fields)):
            if method == "bind":
                yield from (field.value for field in fields)
            yield from _bound_fields(inner)
        case _:
            pass


def _renders(node: ast.expr, tainted: set[str], name: str, imports: ImportIndex) -> bool:
    match node:
        case ast.Name(id=local):
            return local in tainted
        case ast.Call(func=ast.Name(id="str" | "repr" as builtin), args=[argument]) if imports.builtin_is_unshadowed(
            builtin
        ):
            return _renders(argument, tainted, name, imports)
        case ast.Call(func=ast.Attribute(value=ast.Name(id=error), attr="errors" | "json")) if error == name:
            return True
        case ast.Subscript(value=value, slice=ast.Slice() | ast.UnaryOp() | ast.Constant(value=int())):
            return _renders(value, tainted, name, imports)
        case ast.Subscript(value=value, slice=ast.Constant(value=str(key))):
            return key in _REJECTED_VALUE_KEYS and _renders(value, tainted, name, imports)
        case ast.ListComp(elt=element, generators=[source]) | ast.GeneratorExp(elt=element, generators=[source]):
            return (
                isinstance(source.target, ast.Name)
                and _renders(source.iter, tainted, name, imports)
                and _renders(element, tainted | {source.target.id}, name, imports)
            )
        case ast.Call(func=ast.Attribute(attr="join"), args=[parts]):
            return _renders(parts, tainted, name, imports)
        case ast.Call(func=ast.Attribute(attr="format"), args=arguments, keywords=keywords):
            return any(_renders(argument, tainted, name, imports) for argument in arguments) or any(
                _renders(keyword.value, tainted, name, imports) for keyword in keywords
            )
        case ast.JoinedStr(values=values):
            return any(
                isinstance(value, ast.FormattedValue) and _renders(value.value, tainted, name, imports)
                for value in values
            )
        case ast.BinOp(left=left, op=ast.Mod() | ast.Add(), right=right):
            return _renders(left, tainted, name, imports) or _renders(right, tainted, name, imports)
        case ast.Tuple(elts=elements) | ast.List(elts=elements):
            return any(_renders(element, tainted, name, imports) for element in elements)
        case ast.Dict(values=values):
            return any(_renders(value, tainted, name, imports) for value in values)
        case _:
            return False
