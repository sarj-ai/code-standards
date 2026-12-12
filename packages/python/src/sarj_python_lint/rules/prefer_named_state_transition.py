import ast
from collections import defaultdict
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sqlglot import exp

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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value
from sarj_python_lint.rules._store_sql import query_owner, sql_child, sql_children


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._store_writes import Function


_COLLECTIONS = frozenset(
    {"tuple", "list", "set", "frozenset", "Sequence", "Collection", "Iterable", "AbstractSet", "Set"}
)
_RECEIVERS = frozenset({"self", "cls"})
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_PAIR = 2
_EXECUTIONS = frozenset({"execute", "executemany"})
_FORMAT_HOLE = re.compile(r"(?<!\{)\{(?:[A-Za-z_]\w*|\d*)\}(?!\})")
_HOLE = "__sarj_sql_hole__"

_MATCH = """\
from enum import StrEnum

from psycopg_pool import AsyncConnectionPool


class LicenseStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


class LicenseStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def set_status(
        self, license_id: str, status: LicenseStatus, *, expected: tuple[LicenseStatus, ...]
    ) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE license SET status = %s WHERE id = %s AND status = ANY(%s)",
                (status, license_id, list(expected)),
            )
            return cur.rowcount > 0
"""

_NO_MATCH = """\
from enum import StrEnum
from typing import Literal

from psycopg_pool import AsyncConnectionPool


class LicenseStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    REVOKED = "revoked"


type HeldStatus = Literal[LicenseStatus.ACTIVE, LicenseStatus.SUSPENDED]
HELD_STATUSES: tuple[HeldStatus, ...] = (LicenseStatus.ACTIVE, LicenseStatus.SUSPENDED)


class LicenseStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def set_held_status(self, license_id: str, status: HeldStatus) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE license SET status = %s WHERE id = %s AND status = ANY(%s)",
                (status, license_id, list(HELD_STATUSES)),
            )
            return cur.rowcount > 0

    async def reinstate(self, license_id: str) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE license SET status = 'suspended' WHERE id = %s AND status = 'revoked'",
                (license_id,),
            )
            return cur.rowcount > 0
"""


class _StateParameter(NamedTuple):
    name: str
    enum: ast.ClassDef
    collection: bool


class _Update(NamedTuple):
    function: Function
    statement: exp.Update
    execution: ast.Call


class _OpenTransition(NamedTuple):
    function: Function
    enum: str
    parameters: tuple[str, ...]
    column: str


@final
class PreferNamedStateTransition(ProjectRule):
    id = "prefer-named-state-transition"
    code = "SARJ602"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Name each state transition instead of taking its source and target as parameters of one state enum.",
        rationale=(
            "A writer that takes a target state and an expected source state of the same enum, and binds both into "
            "one `UPDATE` that sets a column and guards that column, accepts every pair of members. Callers can "
            "request transitions the machine never makes, such as reviving a terminal row or skipping a side "
            "effect another writer performs for that target, and only review notices."
        ),
        remediation=(
            "Give each transition its own method with its source in the SQL, or type the target and source as "
            "`Literal` subsets (or one transition enum) so only legal pairs type-check."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only functions with at least two parameters annotated with one first-party closed enum (directly, "
                "as `T | None`, or as a homogeneous `tuple`/`Sequence`/`set`-style collection of it), at least one "
                "of them a single member."
            ),
            (
                "Reports only when a psycopg execution in the function runs an `UPDATE` that sets a column from a "
                "placeholder and compares the same column with a placeholder in `WHERE`, and its parameters "
                "reference two of those enum parameters."
            ),
            (
                "Observers (analytics events, assertion records) and in-memory state assignments are not inspected; "
                "tests and generated files are skipped."
            ),
        ),
        examples={
            "open-transition-writer": RuleExample(
                scenario="open-state-transition",
                title="A store writer takes a target status and the statuses it may leave",
                outcome=ExampleOutcome.MATCH,
                files={"app/license_store.py": _MATCH},
                focus_path="app/license_store.py",
                expected_count=1,
                public=True,
            ),
            "named-transitions": RuleExample(
                scenario="open-state-transition",
                title="Each transition is a method whose source is fixed",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/license_store.py": _NO_MATCH},
                focus_path="app/license_store.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.tree is None or context.generated or is_test_path(context.path):
            return []
        queries = tuple(_updates(context))
        if not queries:
            return []
        contracts = DeclaredContracts(context)
        diagnostics: list[Diagnostic] = []
        reported: set[int] = set()
        for query in queries:
            transition = _open_transition(query, contracts)
            if transition is None or id(transition.function) in reported:
                continue
            reported.add(id(transition.function))
            function = transition.function
            if context.suppressions.is_suppressed(function.lineno, self.code):
                continue
            names = " and ".join(f"`{name}`" for name in transition.parameters)
            diagnostics.append(
                Diagnostic(
                    context.path,
                    function.lineno,
                    function.col_offset + 1,
                    self.code,
                    f"`{function.name}` takes {names}, all `{transition.enum}`, and writes them as the target and "
                    f"source of `{transition.column}` in one `UPDATE`, so every pair of members is a legal call. "
                    "Give each transition its own method with its source fixed, or type the target and source as "
                    "`Literal` subsets.",
                    severity=Severity.WARNING,
                )
            )
        return diagnostics


def _open_transition(query: _Update, contracts: DeclaredContracts) -> _OpenTransition | None:
    function = query.function
    if (column := _guarded_set_column(query.statement)) is None:
        return None
    bound = _bound_names(query.execution)
    for group in _state_groups(function, contracts):
        used = tuple(parameter for parameter in group if parameter.name in bound)
        if len(used) >= _PAIR and any(not parameter.collection for parameter in used):
            return _OpenTransition(function, used[0].enum.name, tuple(item.name for item in used), column)
    return None


def _updates(context: PythonFileContext) -> Iterator[_Update]:
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- parse only files with writers.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- parse only files with writers.

    for call in context.nodes(ast.Call):
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in _EXECUTIONS or not call.args:
            continue
        function = query_owner(call, context).method
        text = _sql_text(call.args[0])
        if function is None or text is None or "UPDATE" not in text.upper():
            continue
        try:
            statements = parse_postgres(_FORMAT_HOLE.sub(_HOLE, text))
        except SqlglotError, RecursionError:
            continue
        yield from (_Update(function, statement, call) for statement in statements if type(statement) is exp.Update)


def _sql_text(expression: ast.expr) -> str | None:
    if (literal := sql_string_value(expression, interpolation_placeholder=_HOLE)) is not None:
        return literal
    match expression:
        case ast.Call(func=ast.Attribute(attr="format", value=value)):
            return _sql_text(value)
        case ast.Call(func=ast.Name(id="SQL") | ast.Attribute(attr="SQL"), args=[argument], keywords=[]):
            return _sql_text(argument)
        case _:
            return None


def _state_groups(function: Function, contracts: DeclaredContracts) -> Iterator[tuple[_StateParameter, ...]]:
    groups: defaultdict[int, list[_StateParameter]] = defaultdict(list)
    for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if argument.arg in _RECEIVERS or argument.annotation is None:
            continue
        parameter = _state_parameter(argument, contracts)
        if parameter is not None:
            groups[id(parameter.enum)].append(parameter)
    for group in groups.values():
        if len(group) >= _PAIR:
            yield tuple(group)


def _state_parameter(argument: ast.arg, contracts: DeclaredContracts) -> _StateParameter | None:
    annotation = argument.annotation
    if annotation is None:
        return None
    match annotation:
        case (
            ast.BinOp(op=ast.BitOr(), left=inner, right=ast.Constant(value=None))
            | ast.BinOp(op=ast.BitOr(), left=ast.Constant(value=None), right=inner)
        ):
            annotation = inner
        case _:
            pass
    collection = False
    match annotation:
        case ast.Subscript(value=ast.Name(id=name) | ast.Attribute(attr=name), slice=ast.Tuple(elts=[element, *_])) if (
            name in _COLLECTIONS
        ):
            collection = True
            annotation = element
        case ast.Subscript(value=ast.Name(id=name) | ast.Attribute(attr=name), slice=element) if name in _COLLECTIONS:
            collection = True
            annotation = element
        case _:
            pass
    match annotation:
        case ast.Name() | ast.Attribute():
            declared = contracts.class_type(annotation)
        case _:
            return None
    if declared is None or len(declared.declaration.bases) != 1:
        return None
    enum = declared.declaration
    if stdlib_enum_base(
        enum.bases[0], contracts.imports_for(declared.unit)
    ) not in _ENUM_BASES or not class_enum_members(enum):
        return None
    return _StateParameter(argument.arg, enum, collection)


def _guarded_set_column(statement: exp.Expr) -> str | None:
    if (where := sql_child(statement, "where")) is None:
        return None
    guarded = {
        column.name.lower()
        for predicate in where.find_all(exp.EQ, exp.NEQ, exp.In)
        if isinstance(column := sql_child(predicate, "this"), exp.Column) and any(predicate.find_all(exp.Placeholder))
    }
    for assignment in sql_children(statement, "expressions"):
        match assignment, sql_child(assignment, "this"), sql_child(assignment, "expression"):
            case exp.EQ(), exp.Column() as target, exp.Placeholder() if target.name.lower() in guarded:
                return target.name
            case _:
                pass
    return None


def _bound_names(execution: ast.Call) -> frozenset[str]:
    arguments = [*execution.args[1:], *(keyword.value for keyword in execution.keywords if keyword.arg != "query")]
    return frozenset(node.id for argument in arguments for node in ast.walk(argument) if isinstance(node, ast.Name))
