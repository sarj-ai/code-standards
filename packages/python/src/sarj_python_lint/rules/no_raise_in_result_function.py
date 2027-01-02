import ast
import builtins
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal, final, override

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
from sarj_python_lint.rules._ast_names import root_name, terminal_name
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules._tagged_outcomes import Reference, TaggedOutcomes, reference_binding


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import SymbolRef


type _Function = ast.FunctionDef | ast.AsyncFunctionDef
_FAILURE_TAGS = frozenset({"failure", "error", "err"})
_DEFECTS = frozenset({"AssertionError", "NotImplementedError"})
_AWAITABLES = frozenset(
    f"{module}.{name}" for module in ("collections.abc", "typing") for name in ("Awaitable", "Coroutine")
)
_MAX_ANCESTORS = 16
_PROJECT = "[project]\nname = 'webhooks'\nversion = '0.1.0'\n"
_RESULT = """from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class Success[T]:
    value: T
    kind: Literal["success"] = "success"


@dataclass(frozen=True, slots=True)
class Failure[E]:
    error: E
    kind: Literal["failure"] = "failure"


type Result[T, E] = Success[T] | Failure[E]
"""
_ERRORS = """class AppError(Exception):
    pass


class NotFoundError(AppError):
    pass


class LabelTakenError(AppError):
    pass
"""
_IMPORTS = """from dataclasses import dataclass

from psycopg.errors import UniqueViolation

from app.errors import LabelTakenError, NotFoundError
from app.models import Webhook
from app.result import Failure, Result, Success


@dataclass(frozen=True, slots=True)
class LimitReached:
    limit: int


"""
_RAISING = (
    _IMPORTS
    + """class WebhookStore:
    async def replace(self, webhook: Webhook) -> Result[Webhook, LimitReached]:
        if await self._count() >= 100:
            return Failure(LimitReached(limit=100))
        saved = await self._write(webhook)
        if saved is None:
            raise NotFoundError(webhook.id)
        return Success(saved)

    async def _write(self, webhook: Webhook) -> Webhook | None:
        try:
            return await self.rows.upsert(webhook)
        except UniqueViolation:
            raise LabelTakenError(webhook.label) from None
"""
)
_RETURNING = """from dataclasses import dataclass

from psycopg.errors import UniqueViolation

from app.models import Webhook, WebhookId
from app.result import Failure, Result, Success


@dataclass(frozen=True, slots=True)
class LimitReached:
    limit: int


@dataclass(frozen=True, slots=True)
class WebhookNotFound:
    webhook_id: WebhookId


@dataclass(frozen=True, slots=True)
class LabelTaken:
    label: str


type ReplaceRefusal = LimitReached | WebhookNotFound | LabelTaken


class WebhookStore:
    async def replace(self, webhook: Webhook) -> Result[Webhook, ReplaceRefusal]:
        if await self._count() >= 100:
            return Failure(LimitReached(limit=100))
        written = await self._write(webhook)
        if isinstance(written, Failure):
            return Failure(written.error)
        if written.value is None:
            return Failure(WebhookNotFound(webhook.id))
        return Success(written.value)

    async def _write(self, webhook: Webhook) -> Result[Webhook | None, LabelTaken]:
        try:
            return Success(await self.rows.upsert(webhook))
        except UniqueViolation:
            return Failure(LabelTaken(webhook.label))
"""
_TRANSACTION = """from dataclasses import dataclass

from psycopg import AsyncConnection

from app.errors import LabelTakenError
from app.models import Webhook, insert_missing
from app.result import Result, Success


@dataclass(frozen=True, slots=True)
class LimitReached:
    limit: int


async def create_many(conn: AsyncConnection, drafts: list[Webhook]) -> Result[list[Webhook], LimitReached]:
    async with conn.transaction():
        created = await insert_missing(conn, drafts)
        if len(created) != len(drafts):
            raise LabelTakenError
    return Success(created)
"""
_ROLLED_BACK = """from dataclasses import dataclass

from psycopg import AsyncConnection, Rollback

from app.models import Webhook, insert_missing
from app.result import Failure, Result, Success


@dataclass(frozen=True, slots=True)
class LimitReached:
    limit: int


@dataclass(frozen=True, slots=True)
class LabelTaken:
    pass


type CreateRefusal = LimitReached | LabelTaken


async def create_many(conn: AsyncConnection, drafts: list[Webhook]) -> Result[list[Webhook], CreateRefusal]:
    async with conn.transaction():
        created = await insert_missing(conn, drafts)
        result: Result[list[Webhook], CreateRefusal] = Success(created)
        if len(created) != len(drafts):
            result = Failure(LabelTaken())
            raise Rollback
    return result
"""
_DEFECT_BRANCHES = (
    _IMPORTS
    + """class RowMissingDefect(AssertionError):
    pass


async def save(rows: Rows, draft: Draft) -> Result[Row, LimitReached]:
    try:
        row = await rows.upsert(draft)
    except UniqueViolation as error:
        if error.diag.constraint_name != "row_name_key":
            raise
        return Failure(LimitReached(limit=1))
    if row is None:
        raise RowMissingDefect("INSERT ... RETURNING yielded no row")
    return Success(row)
"""
)
_HANDLED_HERE = (
    _IMPORTS
    + """def load(rows: Rows, key: str) -> Result[Row, LimitReached]:
    try:
        if key not in rows:
            raise NotFoundError(key)
        return Success(rows[key])
    except NotFoundError:
        return Failure(LimitReached(limit=0))
"""
)
_NESTED = (
    _IMPORTS
    + """def reader(rows: Rows) -> Result[Reader, LimitReached]:
    def read(key: str) -> Row:
        if key not in rows:
            raise NotFoundError(key)
        return rows[key]

    return Success(read)
"""
)


def _example(
    title: str, source: str, *, count: int, scenario: Literal["primary", "transaction"] = "primary", public: bool = True
) -> RuleExample:
    return RuleExample(
        title=title,
        scenario=scenario,
        outcome=ExampleOutcome.MATCH if count else ExampleOutcome.NO_MATCH,
        files={"pyproject.toml": _PROJECT, "app/result.py": _RESULT, "app/errors.py": _ERRORS, "app/store.py": source},
        focus_path="app/store.py",
        expected_count=count,
        public=public,
    )


@final
class NoRaiseInResultFunction(ProjectRule):
    id = "no-raise-in-result-function"
    code = "SARJ829"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Return every expected failure from a function that returns a Result; do not also raise.",
        rationale=(
            "A Result return type tells callers that matching Success and Failure covers every expected outcome. "
            "An application exception raised beside it is missing from the type, so an exhaustive caller still "
            "fails at runtime and needs a second try/except that no type checker asks for."
        ),
        remediation=(
            "Return Failure(<reason>) where the exception was raised. Give each failure its own frozen record or enum "
            "member and name the closed union: type SaveRefusal = LimitReached | LabelTaken, then Result[Row, "
            "SaveRefusal]. Let private helpers return a Result too, and pass their failure on with "
            "Failure(written.error), which type-checks when the caller has the wider union. Returning normally commits "
            "an open transaction: to undo earlier writes, assign the Failure, raise psycopg.Rollback inside "
            "conn.transaction(), and return the result after the block. Keep raising for defects and unexpected "
            "driver errors."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "A Result is a union of tagged first-party records in which a generic record has the Literal tag "
                "failure, error or err. Aliases, imports, Awaitable and Coroutine resolve through project source; "
                "third-party result libraries, Result | None and containers of results abstain."
            ),
            (
                "Reports exceptions whose whole ancestry is first-party up to a builtin. Builtin and third-party "
                "exceptions, subclasses of AssertionError or NotImplementedError, exceptions outside Exception, "
                "re-raises and raised variables abstain. SARJ788 covers builtin errors that callers catch."
            ),
            (
                "Follows one call to a private method of the same class when it does not return a Result itself. "
                "Module helpers, deeper calls, other objects and docstrings that promise an exception are not read."
            ),
            "A raise that a handler in the same function may catch is accepted, as are nested functions and tests.",
        ),
        examples={
            "failure-raised-beside-result": _example(
                "A store returns one failure and raises two others", _RAISING, count=2
            ),
            "every-failure-returned": _example(
                "The error union names every way the write can fail", _RETURNING, count=0
            ),
            "failure-raised-in-transaction": _example(
                "The raise is hidden from the type and also rolls back", _TRANSACTION, count=1, scenario="transaction"
            ),
            "rollback-then-failure": _example(
                "Rollback undoes the writes and the Failure is returned", _ROLLED_BACK, count=0, scenario="transaction"
            ),
            "defects-and-driver-errors": _example(
                "A broken invariant and an unexpected driver error still raise", _DEFECT_BRANCHES, count=0, public=False
            ),
            "raise-handled-in-function": _example(
                "The function turns its own exception into a Failure", _HANDLED_HERE, count=0, public=False
            ),
            "nested-function-raises": _example(
                "A nested function has its own return contract", _NESTED, count=0, public=False
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            "raise" not in context.source
            or context.generated
            or context.tree is None
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        return [
            Diagnostic(
                context.path,
                finding.node.lineno,
                finding.node.col_offset + 1,
                self.code,
                finding.message,
                severity=Severity.WARNING,
            )
            for finding in _ResultFailures(context).findings()
            if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
        ]


@dataclass(frozen=True, slots=True)
class _Escape:
    node: ast.Raise | ast.Call
    lineage: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Finding:
    node: ast.Raise | ast.Call
    message: str


@final
class _ResultFailures:
    def __init__(self, context: PythonFileContext) -> None:
        self.context = context
        self.outcomes = TaggedOutcomes(context)
        self.results: dict[_Function, bool] = {}

    def findings(self) -> Iterator[_Finding]:
        raised: dict[_Function, list[_Escape]] = {}
        for statement in self.context.nodes(ast.Raise):
            function = self._function(statement)
            if function is not None and (lineage := self._application_error(statement)):
                raised.setdefault(function, []).append(_Escape(statement, lineage))
        for function, escapes in raised.items():
            leaving = [escape for escape in escapes if not self._may_be_caught(escape, function)]
            if self._returns_result(function):
                yield from (self._finding(function, escape, "raises") for escape in leaving)
            elif leaving:
                yield from self._through_callers(function, leaving)

    def _through_callers(self, helper: _Function, leaving: Sequence[_Escape]) -> Iterator[_Finding]:
        lineages = dict.fromkeys(escape.lineage for escape in leaving)
        for call in self._method_calls(helper):
            caller = self._function(call)
            if caller is None or not self._returns_result(caller):
                continue
            for lineage in lineages:
                if not self._may_be_caught(escape := _Escape(call, lineage), caller):
                    yield self._finding(caller, escape, f"calls `{helper.name}`, which raises")

    def _method_calls(self, helper: _Function) -> Iterator[ast.Call]:
        owner = self.context.parents.get(helper)
        if not isinstance(owner, ast.ClassDef) or not helper.name.startswith("_") or helper.name.startswith("__"):
            return
        methods = {node for node in owner.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)}
        if sum(method.name == helper.name for method in methods) != 1:
            return
        for call in self.context.nodes(ast.Call):
            match call.func:
                case ast.Attribute(value=ast.Name(id="self" | "cls"), attr=helper.name) if self._runs(call, helper):
                    if self._function(call) in methods:
                        yield call
                case _:
                    pass

    def _function(self, node: ast.AST) -> _Function | None:
        provenance = self.context.static_resource_provenance
        scope = provenance.scope(node)
        while isinstance(scope, ast.ListComp | ast.SetComp | ast.DictComp):
            scope = provenance.scope(scope)
        return scope if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) else None

    def _runs(self, call: ast.Call, helper: _Function) -> bool:
        return isinstance(helper, ast.FunctionDef) or isinstance(self.context.parents.get(call), ast.Await)

    def _returns_result(self, function: _Function) -> bool:
        if function not in self.results:
            returned = self._awaited(function.returns)
            self.results[function] = returned is not None and any(
                variant.source.node.type_params and any(tags <= _FAILURE_TAGS for tags in variant.tags.values())
                for variant in self.outcomes.variants(Reference(self.context, returned, function))
            )
        return self.results[function]

    def _awaited(self, annotation: ast.expr | None) -> ast.expr | None:
        match annotation:
            case ast.Subscript(value=head, slice=inner) if (
                self.context.annotation_imports.resolved_qualified_name(head) in _AWAITABLES
            ):
                return inner.elts[-1] if isinstance(inner, ast.Tuple) else inner
            case _:
                return annotation

    def _application_error(self, statement: ast.Raise) -> tuple[str, ...]:
        target = statement.exc.func if isinstance(statement.exc, ast.Call) else statement.exc
        if not isinstance(target, ast.Name | ast.Attribute) or (root := root_name(target)) is None:
            return ()
        binding = self.context.static_resource_provenance.binding(root, statement)
        unit = self.outcomes.contracts.unit
        if unit is None or not isinstance(binding, ast.ClassDef | ast.alias):
            return ()
        lineage = self._lineage(self.outcomes.contracts.project.resolve(unit, target))
        return lineage if "Exception" in lineage and _DEFECTS.isdisjoint(lineage) else ()

    def _lineage(self, raised: SymbolRef | None) -> tuple[str, ...]:
        project = self.outcomes.contracts.project
        lineage: dict[str, None] = {}
        pending = [raised]
        while pending:
            symbol = pending.pop()
            owner = project.source_unit(symbol.module) if symbol is not None else None
            summary = (
                project.class_for(owner, ast.Name(symbol.name)) if symbol is not None and owner is not None else None
            )
            if summary is None or len(lineage) >= _MAX_ANCESTORS:
                return ()
            lineage[summary.symbol.name] = None
            for base in summary.bases:
                if base.module == summary.symbol.module and (builtin := _BUILTIN_LINEAGES.get(base.name)):
                    lineage.update(dict.fromkeys(builtin))
                else:
                    pending.append(base)
        return tuple(lineage)

    def _may_be_caught(self, escape: _Escape, function: _Function) -> bool:
        child: ast.AST = escape.node
        while child is not function:
            parent = self.context.parents[child]
            if isinstance(parent, ast.Try | ast.TryStar) and child in parent.body:
                for handler in parent.handlers:
                    if self._handles(handler, escape.lineage):
                        if _reraises(handler):
                            break
                        return True
            child = parent
        return False

    def _handles(self, handler: ast.ExceptHandler, lineage: Sequence[str]) -> bool:
        if handler.type is None:
            return True
        choices = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        handled = frozenset(lineage)
        return any(
            terminal_name(choice) in handled or isinstance(reference_binding(self.context, choice, choice), ast.Name)
            for choice in choices
        )

    def _finding(self, function: _Function, escape: _Escape, action: str) -> _Finding:
        advice = (
            f"`{function.name}` returns a Result but {action} {escape.lineage[0]}, a failure its return type hides. "
            "Return Failure(<reason>) and add the reason to the error union."
        )
        if self._in_transaction(escape.node, function):
            advice += " To undo earlier writes in this transaction, assign the Failure, raise Rollback, and return it after the block."
        return _Finding(escape.node, advice)

    def _in_transaction(self, node: ast.AST, function: _Function) -> bool:
        while node is not function:
            node = self.context.parents[node]
            if isinstance(node, ast.With | ast.AsyncWith) and any(
                isinstance(item.context_expr, ast.Call) and terminal_name(item.context_expr.func) == "transaction"
                for item in node.items
            ):
                return True
        return False


def _exception_lineages(exported: Mapping[str, object]) -> Mapping[str, tuple[str, ...]]:
    return {
        name: tuple(ancestor.__name__ for ancestor in value.__mro__ if issubclass(ancestor, BaseException))
        for name, value in exported.items()
        if isinstance(value, type) and issubclass(value, BaseException)
    }


_BUILTIN_LINEAGES: Final = _exception_lineages(vars(builtins))


def _reraises(handler: ast.ExceptHandler) -> bool:
    match handler.body[-1]:
        case ast.Raise(exc=None):
            return True
        case ast.Raise(exc=ast.Name(id=name)):
            return name == handler.name
        case _:
            return False
