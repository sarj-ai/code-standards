from __future__ import annotations

import ast
from collections.abc import Sequence
from typing import TYPE_CHECKING, final, override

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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._caught_builtin_calls import builtin_error_name, caught_builtin_calls
from sarj_python_lint.rules._exception_classes import exception_class_facts, plain_body


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext

_GENERIC_ERRORS = ("Exception", "RuntimeError", "ValueError", "TypeError", "SystemExit")
_MESSAGE_AND_RAISE = 2


@final
class PreferExceptionPropagation(ProjectRule):
    id = "prefer-exception-propagation"
    code = "SARJ585"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Propagate exceptions instead of replacing them with message-only generic errors.",
        rationale=(
            "Catching an exception only to copy its text into a generic error loses the original error type "
            "and adds a handler without recovery or additional context. Callers then cannot classify the original failure."
        ),
        remediation=(
            "Remove the message-only handler and let the original exception propagate. When the replacement is a "
            "first-party class that a caller catches to recover, return that outcome as a typed result variant instead. Preserve "
            "intentional public exception contracts, privacy, retries and cleanup. Keep an explained exact-code "
            "exception when the generic exception type is an intentional boundary contract."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Changing an exception type can affect callers, so no automatic rewrite is offered.",
            (
                "Checks handlers that only raise builtin Exception, RuntimeError, ValueError, TypeError or SystemExit "
                "with a constant message, str(caught_error) or an equivalent single-field f-string, optionally through "
                "one local message assignment. Explicit from None does not justify an otherwise redundant wrapper. "
                "Bare rethrows belong to Ruff TRY201/TRY203."
            ),
            (
                "Also checks the same message-only raise of a first-party exception class whose body holds only a docstring or "
                "pass and whose ancestry is first-party or builtin. A class registered (directly or through a base) as an "
                "application exception handler is the HTTP protocol and abstains. With the project index the message says whether any "
                "non-test handler, isinstance check or mapping names the class or a first-party base (return a result) or "
                "none does (propagate); without it, both remedies are named."
            ),
            (
                "Additional context or formatting, classes with fields or methods, keyword metadata, logging, retries and "
                "other handler statements remain allowed. Finally blocks must remain when removing a redundant handler. "
                "A required generic public/privacy boundary needs an exact-code justified exception. Shadowed builtins, "
                "dynamic bindings, generated and malformed files abstain."
            ),
            (
                "Pydantic turns only ValueError and AssertionError raised in a validator into a ValidationError, so a "
                "ValueError wrapper of any other caught class in a validator, or in a function it calls directly, abstains. "
                "Chaining a new literal ValueError message from a caught ValueError also abstains in that scope."
            ),
        ),
        examples={
            "constant-cli-replacement": RuleExample(
                scenario="constant-replacement",
                title="A generic CLI replacement hides the original failure",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/send.py": "try:\n    send()\nexcept (OSError, ValueError):\n    message = 'Request failed'\n    raise SystemExit(message) from None\n"
                },
                focus_path="app/send.py",
                expected_count=1,
                public=True,
            ),
            "unwrapped-failure": RuleExample(
                scenario="constant-replacement",
                title="The original failure retains its type and context",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/send.py": "send()\n"},
                focus_path="app/send.py",
                expected_count=0,
                public=True,
            ),
            "message-only-wrapper": RuleExample(
                title="The wrapper only copies the original message",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/send.py": "try:\n    send()\nexcept Exception as error:\n    raise RuntimeError(str(error)) from error\n"
                },
                focus_path="app/send.py",
                expected_count=1,
                public=True,
            ),
            "propagate": RuleExample(
                title="Let the original exception reach its owner",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/send.py": "send()\n"},
                focus_path="app/send.py",
                expected_count=0,
                public=True,
            ),
            "first-party-relabel": RuleExample(
                scenario="first-party-relabel",
                title="A field-less first-party class only relabels the caught error",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/embedding.py": "import numpy as np\nclass EmbedderError(Exception):\n    pass\n"
                    "def vectors(raw: list[list[float]]) -> np.ndarray:\n    try:\n        return np.asarray(raw, dtype=np.float32)\n"
                    "    except ValueError as error:\n        raise EmbedderError(str(error)) from error\n"
                },
                focus_path="app/embedding.py",
                expected_count=1,
                public=True,
            ),
            "first-party-relabel-removed": RuleExample(
                scenario="first-party-relabel",
                title="The conversion error reaches the caller unchanged",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/embedding.py": "import numpy as np\ndef vectors(raw: list[list[float]]) -> np.ndarray:\n"
                    "    return np.asarray(raw, dtype=np.float32)\n"
                },
                focus_path="app/embedding.py",
                expected_count=0,
                public=True,
            ),
            "privacy-boundary": RuleExample(
                title="A privacy boundary deliberately sanitizes the failure",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/send.py": "try:\n    send()\nexcept ProviderError:\n    raise TaskFailureError('Provider failed', retriable=True) from None\n"
                },
                focus_path="app/send.py",
                expected_count=0,
                public=False,
            ),
            "validator-conversion": RuleExample(
                title="A validator converts a read failure into a validation error",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/config.py": "from pydantic import BaseModel, field_validator\nclass Config(BaseModel):\n"
                    "    key_file: str\n    @field_validator('key_file')\n    @classmethod\n"
                    "    def readable(cls, value: str) -> str:\n        try:\n            open(value).close()\n"
                    "        except OSError:\n            raise ValueError('key file is not readable') from None\n"
                    "        return value\n"
                },
                focus_path="app/config.py",
                expected_count=0,
                public=False,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or context.tree is None or "except" not in context.symbol_source:
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        findings: list[Diagnostic] = []
        for node in context.nodes(ast.Try, ast.TryStar):
            for handler in node.handlers:
                error = _message_only_raise(handler, facts)
                if error is None or _suppressed_header(handler, context) or _validation_error(handler, error, facts):
                    continue
                if _generic_error(error, facts):
                    message = (
                        "This handler only replaces the failure with a generic message; let the original exception propagate. "
                        "Preserve cleanup and use an exact-code exception for a required public/privacy boundary."
                    )
                elif (relabel := _first_party_relabel(error, context)) is not None:
                    message = relabel
                else:
                    continue
                findings.append(
                    Diagnostic(
                        context.path,
                        handler.lineno,
                        handler.col_offset + 1,
                        self.code,
                        message,
                        severity=Severity.ERROR,
                    )
                )
        return findings


def _suppressed_header(handler: ast.ExceptHandler, context: PythonFileContext) -> bool:
    stop = max(handler.lineno + 1, handler.body[0].lineno)
    return any(context.suppressions.is_suppressed(line, "SARJ585") for line in range(handler.lineno, stop))


def _generic_error(error: ast.Call, facts: AnnotationOrigins) -> bool:
    return any(
        facts.builtin(error.func, name, error) or facts.qualified(error.func, error) == f"builtins.{name}"
        for name in _GENERIC_ERRORS
    )


def _validation_error(handler: ast.ExceptHandler, error: ast.Call, facts: AnnotationOrigins) -> bool:
    if builtin_error_name(error.func, facts) != "ValueError":
        return False
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    if all(choice is not None and builtin_error_name(choice, facts) == "ValueError" for choice in caught):
        raised = handler.body[-1]
        argument = _message_argument(handler.body, error.args[0], handler.name)
        if not (
            isinstance(raised, ast.Raise)
            and isinstance(raised.cause, ast.Name)
            and raised.cause.id == handler.name
            and isinstance(argument, ast.Constant)
            and isinstance(argument.value, str)
            and argument.value.strip()
        ):
            return False
    scope = facts.provenance.scope(handler)
    return (
        isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef)
        and scope in caught_builtin_calls(facts.context).validators
    )


def _first_party_relabel(error: ast.Call, context: PythonFileContext) -> str | None:
    if not isinstance(error.func, ast.Name):
        return None
    name = error.func.id
    classes = exception_class_facts(context)
    known = classes.exception_class(name)
    if known is None or not plain_body(known.node) or classes.framework_protocol(name):
        return None
    if classes.handled(name):
        return (
            f"This handler only relabels the caught failure as `{name}`, which carries nothing but the message. A caller "
            f"catches `{name}` (or its base) to recover, so return that outcome from this function as a typed result "
            "variant instead of raising."
        )
    if context.session.project is None:
        return (
            f"This handler only relabels the caught failure as `{name}`, which carries nothing but the message. Let the "
            "original exception propagate, or return a typed result variant if a caller must recover from it."
        )
    return (
        f"This handler only relabels the caught failure as `{name}`, which carries nothing but the message, and no "
        f"handler names `{name}` or its bases. Remove the handler so the original exception propagates."
    )


def _message_only_raise(handler: ast.ExceptHandler, facts: AnnotationOrigins) -> ast.Call | None:
    if handler.type is None:
        return None
    body = handler.body
    if not 1 <= len(body) <= _MESSAGE_AND_RAISE:
        return None
    last = body[-1]
    if not isinstance(last, ast.Raise):
        return None
    if last.cause is not None and not (
        (isinstance(last.cause, ast.Constant) and last.cause.value is None)
        or (isinstance(last.cause, ast.Name) and last.cause.id == handler.name)
    ):
        return None
    error = last.exc
    if not isinstance(error, ast.Call) or len(error.args) != 1 or error.keywords:
        return None
    argument = _message_argument(body, error.args[0], handler.name)
    if argument is not None and (
        (isinstance(argument, ast.Constant) and isinstance(argument.value, str))
        or (handler.name is not None and _caught_message(argument, handler.name, facts))
    ):
        return error
    return None


def _message_argument(body: Sequence[ast.stmt], argument: ast.expr, caught: str | None) -> ast.expr | None:
    if len(body) == 1:
        return argument
    assignment = body[0]
    if not isinstance(assignment, ast.Assign) or len(assignment.targets) != 1:
        return None
    target = assignment.targets[0]
    if not isinstance(target, ast.Name) or target.id == caught:
        return None
    if not isinstance(argument, ast.Name) or argument.id != target.id:
        return None
    return assignment.value


def _caught_message(expression: ast.expr, caught: str, facts: AnnotationOrigins) -> bool:
    if isinstance(expression, ast.Call):
        return (
            facts.builtin(expression.func, "str", expression)
            and len(expression.args) == 1
            and not expression.keywords
            and isinstance(expression.args[0], ast.Name)
            and expression.args[0].id == caught
        )
    if not isinstance(expression, ast.JoinedStr) or len(expression.values) != 1:
        return False
    field = expression.values[0]
    return (
        isinstance(field, ast.FormattedValue)
        and field.conversion in {-1, ord("s")}
        and field.format_spec is None
        and isinstance(field.value, ast.Name)
        and field.value.id == caught
    )
