import ast
import re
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
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._logging import LOG_METHODS
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_LOGURU_LOGGER: Final = "loguru.logger"
_LOGURU_METHODS: Final = LOG_METHODS - {"fatal", "warn"}
_CHAIN_METHODS: Final = frozenset({"bind", "opt", "patch"})
_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_NUMBER_BUILTINS: Final = frozenset({"abs", "bool", "float", "id", "int", "len", "ord", "round"})
_NUMBER_TYPES: Final = frozenset({"bool", "float", "int"})
_NUMBER_SPEC: Final = re.compile(r"[^{}]*[bdeEfFgGnoxX%]")
_TEXT_CONVERSION: Final = re.compile(r"%(?:\([^()]*\))?[-+ #0]*[0-9*]*(?:\.[0-9*]+)?[rsa]")
_ERROR_TYPE: Final = re.compile(r"(?:Error|Exception|ExceptionGroup)$")
_DEEPEST_LOCAL: Final = 8
_MESSAGE = (
    "This message already contains runtime text, and Loguru formats it again because the call passes other arguments. "
    "A brace in that text raises an error instead of logging, or is replaced by another argument. Use a fixed message "
    'with a `{}` placeholder and pass the text as an argument: `logger.warning("upload failed: {}", error, job_id=job_id)`.'
)
_REJECTED = """\
from loguru import logger


def report(job_id: str, error: OSError) -> None:
    logger.warning(f"upload failed: {error}", job_id=job_id)
"""
_ACCEPTED = """\
from loguru import logger


def report(job_id: str, error: OSError) -> None:
    logger.warning("upload failed: {}", error, job_id=job_id)
"""


@final
class NoLoguruRenderedTemplate(Rule):
    id = "no-loguru-rendered-template"
    code = "SARJ858"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Do not pass already rendered text to Loguru as the template for other arguments.",
        rationale=(
            "When a Loguru call has any argument besides the message, Loguru runs `message.format(*args, **kwargs)`. "
            "If the message was already rendered with an f-string, `str(error)` or similar, a brace in the value, such "
            "as a JSON reply or a URL path, becomes a placeholder. The log call then raises `ValueError` or `KeyError` "
            "in the code that wanted to log, often inside an error handler, or it prints another argument's value."
        ),
        remediation=(
            "Write a fixed message with `{}` placeholders and pass the values as arguments. Keyword arguments still "
            "become structured fields. To keep a finished message, attach the fields with `logger.bind(...)` and pass "
            "no other argument to the log call."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks calls on `logger` imported from loguru, directly, through `bind`, `opt` or `patch`, or through a name assigned once to such a chain. Wrappers and loggers received as parameters are not followed.",
            "Follows f-strings, `+`, `%`, `.format()`, `.join()`, `repr()`, `str()` of an exception, both branches of a conditional, and a local name assigned once to one of these. A message that comes from a parameter, an attribute or any other call is accepted, because it may be a template.",
            "Values that cannot contain a brace are accepted: module-level names, literals, numeric format specifications, calls such as `len()`, indexes from `range` and `enumerate`, and parameters annotated `int`, `float`, `bool` or `Literal[...]`. So is a value whose braces are doubled with `.replace()` in the same function.",
            "A call that forwards the function's own `*args` or `**kwargs` is accepted when the message contains a parameter, which may be the caller's template. So is a call with positional arguments whose visible text has no placeholder.",
            "`opt(record=True)` also formats the message when no argument is passed; that form is not reported.",
            "Ruff G004 also reports f-strings when `loguru.logger` is listed in `logger-objects`, whether or not Loguru formats them again. Tests and generated files are excluded.",
        ),
        examples={
            "rendered-message-with-field": RuleExample(
                title="An f-string becomes the template for the keyword argument",
                outcome=ExampleOutcome.MATCH,
                files={"jobs/upload.py": _REJECTED},
                focus_path="jobs/upload.py",
                expected_count=1,
                public=True,
            ),
            "fixed-message-with-field": RuleExample(
                title="The message is fixed and the text is an argument",
                outcome=ExampleOutcome.NO_MATCH,
                files={"jobs/upload.py": _ACCEPTED},
                focus_path="jobs/upload.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "loguru" not in context.symbol_source
            or context.tree is None
            or context.generated
            or is_test_path(context.path)
        ):
            return []
        values = _Values(context)
        return [
            Diagnostic(context.path, call.lineno, call.col_offset + 1, self.code, _MESSAGE, severity=Severity.WARNING)
            for call in context.nodes(ast.Call)
            if _formats_rendered_text(call, values) and not context.suppressions.is_suppressed(call.lineno, self.code)
        ]


def _formats_rendered_text(call: ast.Call, values: _Values) -> bool:
    match call.func:
        case ast.Attribute(attr=method, value=receiver) if method in _LOGURU_METHODS:
            arguments = call.args[1:] if method == "log" else call.args
        case _:
            return False
    match arguments:
        case [ast.Starred(), *_]:
            return False
        case [message, *others] if others or call.keywords:
            return (
                values.rendered(message)
                and values.is_loguru(receiver)
                and not (others and not _shows_placeholder(message, values))
                and not values.forwards_template(call, message)
            )
        case _:
            return False


def _shows_placeholder(message: ast.expr, values: _Values) -> bool:
    return any(
        isinstance(node, ast.Constant) and isinstance(node.value, str) and "{" in node.value
        for node in walk(values.resolved(message))
    )


@final
class _Values:
    def __init__(self, context: PythonFileContext) -> None:
        self._context = context
        self._inventory = context.binding_inventory

    def is_loguru(self, receiver: ast.expr, depth: int = 0) -> bool:
        match receiver:
            case ast.Call(func=ast.Attribute(attr=method, value=inner)) if method in _CHAIN_METHODS:
                return self.is_loguru(inner, depth)
            case ast.Name() if depth < _DEEPEST_LOCAL and (value := self._assigned(receiver)) is not None:
                return self.is_loguru(value, depth + 1)
            case ast.Name() | ast.Attribute():
                return self._context.imports.resolved_qualified_name(receiver) == _LOGURU_LOGGER
            case _:
                return False

    def resolved(self, message: ast.expr) -> ast.expr:
        for _ in range(_DEEPEST_LOCAL):
            if not isinstance(message, ast.Name) or (value := self._assigned(message)) is None:
                break
            message = value
        return message

    def rendered(self, message: ast.expr, depth: int = 0) -> bool:
        match message:
            case ast.Name() if depth < _DEEPEST_LOCAL and self._is_local(message):
                value = self._assigned(message)
                return value is not None and self.rendered(value, depth + 1)
            case ast.NamedExpr(value=value):
                return self.rendered(value, depth)
            case ast.IfExp(body=body, orelse=orelse):
                return self.rendered(body, depth) or self.rendered(orelse, depth)
            case ast.BoolOp(values=choices):
                return any(self.rendered(choice, depth) for choice in choices)
            case ast.BinOp(op=ast.Add()):
                return self._joins_runtime_text(list(_operands(message)), depth)
            case ast.BinOp(left=ast.Constant(value=str() as template), op=ast.Mod(), right=right):
                return _TEXT_CONVERSION.search(template) is not None and self._is_runtime_text(right)
            case ast.JoinedStr(values=parts):
                return any(self._is_runtime_text(part) for part in parts)
            case ast.Call(func=ast.Attribute(attr="format" | "join", value=ast.Constant(value=str()))):
                return any(self._is_runtime_text(value) for value in _argument_values(message))
            case ast.Call(func=ast.Name(id="repr" | "ascii"), args=[value]):
                return self._is_runtime_text(value)
            case ast.Call(func=ast.Name(id="str"), args=[ast.Name() as value]):
                return self._is_exception(value)
            case _:
                return False

    def forwards_template(self, call: ast.Call, message: ast.expr) -> bool:
        if (function := self._function(call)) is None:
            return False
        forwarded = {item.arg for item in (function.args.vararg, function.args.kwarg) if item is not None}
        unpacked = [item.value for item in call.args if isinstance(item, ast.Starred)]
        unpacked += [item.value for item in call.keywords if item.arg is None]
        if not any(isinstance(value, ast.Name) and value.id in forwarded for value in unpacked):
            return False
        positional = function.args.posonlyargs + function.args.args + function.args.kwonlyargs
        parameters = {item.arg for item in positional} - {"self", "cls"}
        return any(
            isinstance(node, ast.Name) and node.id in parameters and not self._is_exception(node)
            for node in _bare_values(self.resolved(message))
        )

    def _joins_runtime_text(self, operands: Sequence[ast.expr], depth: int) -> bool:
        return any(self.rendered(operand, depth) for operand in operands) or (
            any(_is_text(operand) for operand in operands)
            and any(self._is_runtime_text(operand) for operand in operands)
        )

    def _is_runtime_text(self, value: ast.expr, depth: int = 0) -> bool:
        if depth >= _DEEPEST_LOCAL or _doubles_braces(value):
            return False
        match value:
            case ast.Constant() | ast.Compare() | ast.UnaryOp():
                return False
            case ast.FormattedValue(value=inner, format_spec=spec):
                return not _is_number_spec(spec) and self._is_runtime_text(inner, depth)
            case ast.Name():
                return self._is_runtime_name(value, depth)
            case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=name) if self._is_class_literal(value, name):
                return False
            case ast.Attribute(value=root) | ast.Subscript(value=root):
                return self._is_runtime_text(root, depth)
            case ast.Call(func=ast.Name(id=name)) if name in _NUMBER_BUILTINS:
                return False
            case ast.Call(func=ast.Name(id="str" | "repr" | "ascii"), args=[inner]):
                return self._is_runtime_text(inner, depth)
            case ast.IfExp(body=body, orelse=orelse):
                return self._is_runtime_text(body, depth) or self._is_runtime_text(orelse, depth)
            case ast.BinOp(left=left, right=right):
                return self._is_runtime_text(left, depth) or self._is_runtime_text(right, depth)
            case ast.BoolOp(values=parts) | ast.JoinedStr(values=parts) | ast.Tuple(elts=parts):
                return any(self._is_runtime_text(part, depth) for part in parts)
            case _:
                return True

    def _is_runtime_name(self, name: ast.Name, depth: int) -> bool:
        bindings = self._function_bindings(name)
        if all(isinstance(binding, ast.Name) and self._is_loop_index(binding) for binding in bindings):
            return False
        match bindings:
            case [ast.arg(annotation=ast.Name(id=annotation))] if annotation in _NUMBER_TYPES:
                return False
            case [ast.arg(annotation=ast.Subscript(value=ast.Name(id="Literal")))] | [
                ast.alias() | ast.ClassDef() | ast.FunctionDef() | ast.AsyncFunctionDef()
            ]:
                return False
            case _:
                value = self._assigned(name)
                return value is None or self._is_runtime_text(value, depth + 1)

    def _is_loop_index(self, target: ast.Name) -> bool:
        parents = self._context.parents
        match parents.get(target):
            case ast.For(target=loop_target, iter=ast.Call(func=ast.Name(id="range"))):
                return loop_target is target
            case ast.Tuple(elts=[first, _]) as pair if first is target:
                match parents.get(pair):
                    case ast.For(target=loop_target, iter=ast.Call(func=ast.Name(id="enumerate"))):
                        return loop_target is pair
                    case _:
                        return False
            case _:
                return False

    def _is_exception(self, name: ast.Name) -> bool:
        match self._function_bindings(name):
            case [ast.ExceptHandler(), *_]:
                return True
            case [ast.arg(annotation=ast.Name(id=annotation) | ast.Attribute(attr=annotation))]:
                return _ERROR_TYPE.search(annotation) is not None
            case _:
                return False

    def _is_class_literal(self, node: ast.AST, name: str) -> bool:
        owner = self._inventory.scope(node)
        while owner is not None and not isinstance(owner, ast.ClassDef):
            owner = self._inventory.scope(owner)
        match self._inventory.bindings.get(owner, {}).get(name, ()) if owner is not None else ():
            case [ast.Name() as target]:
                return isinstance(self._stored_value(target), ast.Constant)
            case _:
                return False

    def _is_local(self, name: ast.Name) -> bool:
        return bool(self._function_bindings(name))

    def _function_bindings(self, name: ast.Name) -> Sequence[ast.AST]:
        scope = self._inventory.scope(name)
        innermost = scope
        while scope is not None and not isinstance(scope, ast.Module):
            found = self._inventory.bindings.get(scope, {}).get(name.id, ())
            if found and (scope is innermost or not isinstance(scope, ast.ClassDef)):
                return list(found)
            scope = self._inventory.scope(scope)
        return []

    def _assigned(self, name: ast.Name) -> ast.expr | None:
        bindings = self._function_bindings(name)
        if not bindings and self._context.tree is not None:
            bindings = list(self._inventory.bindings.get(self._context.tree, {}).get(name.id, ()))
        match bindings:
            case [ast.Name() as target]:
                return self._stored_value(target)
            case _:
                return None

    def _stored_value(self, target: ast.Name) -> ast.expr | None:
        match self._context.parents.get(target):
            case ast.Assign(targets=[only], value=value) if only is target:
                return value
            case ast.AnnAssign(value=value) | ast.NamedExpr(value=value):
                return value
            case _:
                return None

    def _function(self, node: ast.AST) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        scope = self._inventory.scope(node)
        return scope if isinstance(scope, _FUNCTIONS) else None


def _operands(expression: ast.expr) -> Iterator[ast.expr]:
    match expression:
        case ast.BinOp(left=left, op=ast.Add(), right=right):
            yield from _operands(left)
            yield from _operands(right)
        case _:
            yield expression


def _bare_values(message: ast.expr) -> Iterator[ast.expr]:
    for operand in _operands(message):
        match operand:
            case ast.JoinedStr(values=parts):
                yield from (part.value for part in parts if isinstance(part, ast.FormattedValue))
            case ast.BinOp(right=ast.Tuple(elts=parts)):
                yield from parts
            case ast.BinOp(right=right):
                yield right
            case ast.Call():
                yield from _argument_values(operand)
            case _:
                yield operand


def _argument_values(call: ast.Call) -> list[ast.expr]:
    return [
        *(item.value if isinstance(item, ast.Starred) else item for item in call.args),
        *(item.value for item in call.keywords),
    ]


def _is_text(operand: ast.expr) -> bool:
    return isinstance(operand, ast.JoinedStr) or (isinstance(operand, ast.Constant) and isinstance(operand.value, str))


def _is_number_spec(spec: ast.expr | None) -> bool:
    match spec:
        case ast.JoinedStr(values=[ast.Constant(value=str() as text)]):
            return _NUMBER_SPEC.fullmatch(text) is not None
        case _:
            return False


def _doubles_braces(value: ast.expr) -> bool:
    return any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "replace"
        and any(isinstance(item, ast.Constant) and item.value in {"{{", "}}"} for item in node.args)
        for node in walk(value)
    )
