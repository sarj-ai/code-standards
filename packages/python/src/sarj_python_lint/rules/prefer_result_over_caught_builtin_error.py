from __future__ import annotations

import ast
from collections.abc import Collection, Mapping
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
from sarj_python_lint.rules._ast_index import has_own_yield
from sarj_python_lint.rules._caught_builtin_calls import BUILTIN_ERRORS, builtin_error_name, caught_builtin_calls
from sarj_python_lint.rules._inherited_contract import inherited_contract
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._suite_flow import previous_statements


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_writes import Function


_REJECT = """from collections.abc import Mapping

from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import ProgrammingError


def require_seedable_database(conninfo: str, routing: Mapping[str, str]) -> str:
    try:
        options = conninfo_to_dict(conninfo)
    except ProgrammingError as error:
        message = "Invalid PostgreSQL connection string"
        raise ValueError(message) from error
    if overrides := sorted({"hostaddr", "service", "servicefile"} & options.keys()):
        message = f"Connection routing overrides: {overrides}"
        raise ValueError(message)
    if environment := sorted(name for name, value in routing.items() if value):
        message = f"Active routing environment variables: {environment}"
        raise ValueError(message)
    host, database = options.get("host"), options.get("dbname")
    if host != "localhost" or database != "sarj":
        message = f"Seed refused for {host}/{database}"
        raise ValueError(message)
    return database


def main(conninfo: str, routing: Mapping[str, str]) -> int:
    try:
        target = require_seedable_database(conninfo, routing)
    except ValueError as error:
        print(error)
        return 2
    print(f"Seeding {target}")
    return 0
"""
_RESULT = """from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Success[T]:
    value: T
    kind: Literal["success"] = "success"


@dataclass(frozen=True, slots=True)
class Failure[E]:
    reason: E
    kind: Literal["failure"] = "failure"


type Result[T, E] = Success[T] | Failure[E]
"""
_ACCEPT = """from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from psycopg.conninfo import conninfo_to_dict
from psycopg.errors import ProgrammingError

from app.result import Failure, Result, Success


@dataclass(frozen=True, slots=True)
class InvalidConnection:
    cause: ProgrammingError


@dataclass(frozen=True, slots=True)
class RoutingOverride:
    kind: Literal["connection", "environment"]
    keys: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class UnsupportedDatabase:
    host: str | None
    database: str | None


type SeedRefusal = InvalidConnection | RoutingOverride | UnsupportedDatabase


def require_seedable_database(conninfo: str, routing: Mapping[str, str]) -> Result[str, SeedRefusal]:
    try:
        options = conninfo_to_dict(conninfo)
    except ProgrammingError as error:
        return Failure(InvalidConnection(error))
    if overrides := tuple(sorted({"hostaddr", "service", "servicefile"} & options.keys())):
        return Failure(RoutingOverride(kind="connection", keys=overrides))
    if environment := tuple(sorted(name for name, value in routing.items() if value)):
        return Failure(RoutingOverride(kind="environment", keys=environment))
    host, database = options.get("host"), options.get("dbname")
    if host != "localhost" or database != "sarj":
        return Failure(UnsupportedDatabase(host, database))
    return Success(database)


def main(conninfo: str, routing: Mapping[str, str]) -> int:
    match require_seedable_database(conninfo, routing):
        case Success(value=target):
            print(f"Seeding {target}")
            return 0
        case Failure(reason=InvalidConnection()):
            print("Invalid PostgreSQL connection string")
        case Failure(reason=RoutingOverride(kind=kind, keys=keys)):
            print(f"Active {kind} routing overrides: {', '.join(keys)}")
        case Failure(reason=UnsupportedDatabase(host=host, database=database)):
            print(f"Seed refused for {host}/{database}")
    return 2
"""


@final
class PreferResultOverCaughtBuiltinError(ProjectRule):
    id = "prefer-result-over-caught-builtin-error"
    code = "SARJ788"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Return a typed outcome for builtin errors handled by first-party callers.",
        rationale=(
            "When a caller handles a specific builtin error from a first-party function, the function's return "
            "type can express the expected rejection and carry the data for its handler."
        ),
        remediation=(
            "Return Success[T] | Failure[Reason] using the project's result pair. Make Reason a Literal "
            "or a union of frozen records that carries the offending values. Let the caller match on the "
            "outcome and format the message. Preserve exceptional failures and resource unwinding."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Requires a direct raise of ValueError, TypeError, PermissionError or RuntimeError and a resolved "
                "non-test call with a handler naming that builtin. Broad and pass-through handlers abstain."
            ),
            (
                "A handler that always ends in typer.Exit, click.exceptions.Exit, SystemExit or sys.exit abstains when "
                "it also catches an exception other than those four builtins and does not bind it."
            ),
            (
                "Uses source-visible local calls, direct imports, and same-class receivers. Pydantic validator "
                "callbacks and their direct callees, inherited contracts, constructors, and generators abstain."
            ),
            (
                "Reports once on the producer signature. Validate cleanup, rollback and error protocols when "
                "changing a return contract. No automatic migration is offered."
            ),
        ),
        examples={
            "seed-refusals-raised": RuleExample(
                title="Database seed refusals arrive as ValueError",
                outcome=ExampleOutcome.MATCH,
                files={"app/seed.py": _REJECT},
                focus_path="app/seed.py",
                expected_count=1,
                public=True,
            ),
            "seed-refusals-returned": RuleExample(
                title="The seed command formats a typed refusal",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/result.py": _RESULT, "app/seed.py": _ACCEPT},
                focus_path="app/seed.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        source = context.symbol_source
        if "raise" not in source or not any(name in source for name in BUILTIN_ERRORS):
            return []
        facts = AnnotationOrigins(context)
        if facts.provenance.wildcard or facts.provenance.dynamic_namespace:
            return []
        raised = _raised_outcomes(facts)
        if not raised:
            return []
        evidence = caught_builtin_calls(context, targets=frozenset(function.name for function in raised))
        return [
            Diagnostic(
                context.path,
                function.lineno,
                function.col_offset + 1,
                self.code,
                _message(function, matches, messages),
                severity=Severity.ERROR,
            )
            for function, messages in raised.items()
            if (matches := evidence.caught.get(function, set()) & messages.keys())
            and function not in evidence.validators
            and not context.suppressions.is_suppressed(function.lineno, self.code)
        ]


def _raised_outcomes(facts: AnnotationOrigins) -> dict[Function, dict[str, set[str]]]:
    found: dict[Function, dict[str, set[str]]] = {}
    eligible: dict[Function, bool] = {}
    for statement in facts.context.nodes(ast.Raise):
        scope = facts.provenance.scope(statement)
        if statement.exc is None or not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        target = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
        if (name := builtin_error_name(target, facts)) is None:
            continue
        if scope not in eligible:
            eligible[scope] = _eligible(scope, facts)
        if eligible[scope]:
            found.setdefault(scope, {}).setdefault(name, set()).add(_raise_template(statement, facts))
    return found


def _eligible(function: Function, facts: AnnotationOrigins) -> bool:
    annotation = function.returns
    if annotation is None or function.name.startswith("__") or has_own_yield(function):
        return False
    owner = facts.context.parents.get(function)
    if not isinstance(owner, ast.ClassDef | ast.Module) or inherited_contract(owner):
        return False
    if any(not _routine_decorator(decorator, facts) for decorator in function.decorator_list):
        return False
    return facts.qualified(annotation, annotation) not in {
        "typing.NoReturn",
        "typing.Never",
        "typing_extensions.NoReturn",
        "typing_extensions.Never",
    }


def _routine_decorator(decorator: ast.expr, facts: AnnotationOrigins) -> bool:
    return (
        isinstance(decorator, ast.Name)
        and decorator.id in {"classmethod", "staticmethod"}
        and facts.builtin(decorator, decorator.id, decorator)
    )


def _raise_template(statement: ast.Raise, facts: AnnotationOrigins) -> str:
    if not isinstance(statement.exc, ast.Call):
        return ""
    if len(statement.exc.args) != 1 or not isinstance(argument := statement.exc.args[0], ast.Name):
        return ast.dump(ast.Tuple(elts=statement.exc.args, ctx=ast.Load()), include_attributes=False)
    owner = facts.context.parents.get(statement)
    preceding = previous_statements(statement, owner) if owner is not None else ()
    for prior in reversed(preceding):
        match prior:
            case (
                ast.Assign(targets=[ast.Name(id=name)], value=value)
                | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
            ) if name == argument.id:
                return ast.dump(value, include_attributes=False)
            case _:
                pass
    return ast.dump(argument, include_attributes=False)


def _message(function: Function, matches: Collection[str], all_messages: Mapping[str, set[str]]) -> str:
    count = sum(len(all_messages[error]) for error in matches)
    exceptions = " or ".join(sorted(matches))
    exits = "one rejection" if count == 1 else f"{count} distinct rejections"
    return (
        f"`{function.name}` raises {exceptions} for {exits} handled by a first-party caller. "
        "Return Success[T] | Failure[Reason] with a Literal or record reason, then match and format it at the caller."
    )
