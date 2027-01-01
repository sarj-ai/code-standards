from __future__ import annotations

import ast
from collections import defaultdict
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._sql import sql_string_value, template_parameters
from sarj_python_lint.rules._store_sql import query_owner, sql_child, sql_children


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlglot import exp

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
_STATE_ENUM_NAME = re.compile(r"(?:Status|State|Phase|Stage)$")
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

_SWITCHED_MATCH = """\
from datetime import datetime
from enum import StrEnum


class LicenseStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class LicenseStore:
    async def record_check(
        self, license_id: str, *, status: LicenseStatus, active_since: datetime | None, error: str | None
    ) -> None: ...


async def record(store: LicenseStore, license_id: str, error: str | None, now: datetime) -> None:
    await store.record_check(
        license_id,
        status=LicenseStatus.ACTIVE if error is None else LicenseStatus.SUSPENDED,
        active_since=now if error is None else None,
        error=error,
    )
"""

_GATED_MATCH = """\
from enum import StrEnum

from psycopg_pool import AsyncConnectionPool


class LicenseStatus(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


class LicenseStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def close_license(self, license_id: str, status: LicenseStatus, *, reason: str | None = None) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE license SET status = %s, revoke_reason = %s WHERE id = %s AND status = 'active'",
                (status, reason, license_id),
            )
            closed = cur.rowcount > 0
        if closed and status is LicenseStatus.REVOKED:
            await self.notify_revoked(license_id, reason)
        return closed

    async def notify_revoked(self, license_id: str, reason: str | None) -> None: ...
"""

_GATED_NO_MATCH = """\
from psycopg_pool import AsyncConnectionPool


class LicenseStore:
    def __init__(self, pool: AsyncConnectionPool) -> None:
        self.pool = pool

    async def revoke(self, license_id: str, *, reason: str) -> bool:
        async with self.pool.connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "UPDATE license SET status = 'revoked', revoke_reason = %s WHERE id = %s AND status = 'active'",
                (reason, license_id),
            )
            revoked = cur.rowcount > 0
        if revoked:
            await self.notify_revoked(license_id, reason)
        return revoked

    async def notify_revoked(self, license_id: str, reason: str) -> None: ...
"""

_SWITCHED_NO_MATCH = """\
from datetime import datetime
from enum import StrEnum


class LicenseStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"


class LicenseStore:
    async def record_active(self, license_id: str, *, at: datetime) -> None: ...

    async def record_suspended(self, license_id: str, *, error: str) -> None: ...


async def record(store: LicenseStore, license_id: str, error: str | None, now: datetime) -> None:
    if error is None:
        await store.record_active(license_id, at=now)
    else:
        await store.record_suspended(license_id, error=error)
"""


class _StateParameter(NamedTuple):
    name: str
    enum: ast.ClassDef
    collection: bool


class _Argument(NamedTuple):
    label: str
    value: ast.expr


class _Candidate(NamedTuple):
    label: str
    state: ast.IfExp
    partner: str


class _SwitchedCall(NamedTuple):
    call: ast.Call
    enum: str
    state: str
    payload: str


class _OpenTransitionCandidate(NamedTuple):
    enum_name: str
    parameters: tuple[str, ...]


class _GatedTarget(NamedTuple):
    function: Function
    state: str
    member: str
    payload: str


@final
class PreferNamedStateTransition(ProjectRule):
    id = "prefer-named-state-transition"
    code = "SARJ602"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary=(
            "Name each state transition instead of choosing it by parameters, and choose a state and its payload in "
            "one branch."
        ),
        rationale=(
            "A writer that takes a target state and an expected source state of the same enum, and binds both into "
            "one `UPDATE` that sets a column and guards that column, accepts every pair of members. Callers can "
            "request transitions the machine never makes, such as reviving a terminal row or skipping a side "
            "effect another writer performs for that target, and only review notices. A writer that takes any "
            "state with an optional payload and then special-cases one member inside its body has the same hole: only "
            "that member needs the payload or the side effect. A call that repeats one condition to choose a state and "
            "its nullable payload hides that the two belong together, whether it writes the state or only builds a "
            "snapshot: an edit to one of the conditions can pair a success state with an error."
        ),
        remediation=(
            "Give each transition its own method with its source in the SQL, or type the target and source as "
            "`Literal` subsets (or one transition enum) so only legal pairs type-check. At a call that "
            "repeats the condition, branch on it once. If the call writes the state, use one named transition per "
            "outcome. If it only builds a value, return a union of frozen models that each carry only their own "
            "payload; where such a value is serialized, keep the null key if readers expect it. When another package owns "
            "the type, build it once in each branch."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "The source and target check covers only functions with at least two parameters annotated with one "
                "first-party closed enum (directly, as `T | None`, or as a homogeneous `tuple`/`Sequence`/`set`-style collection of it), at least one "
                "of them a single member."
            ),
            (
                "It reports only when a psycopg execution in the function runs an `UPDATE` that sets a column from a "
                "placeholder and compares the same column with a placeholder in `WHERE`, and its parameters "
                "reference two of those enum parameters."
            ),
            (
                "A switched call is reported when one argument is `A.X if test else A.Y` over a first-party closed "
                "enum named `*Status`, `*State`, `*Phase` or `*Stage`, and another argument of the same call is a "
                "conditional expression on the same `test` with a `None` branch. The callee is not inspected, so "
                "constructors and observers are reported too."
            ),
            (
                "A writer is also reported when it binds one `*Status`/`*State`/`*Phase`/`*Stage` enum parameter "
                "and a `T | None` parameter into an `UPDATE` that sets a column from a placeholder, and its body "
                "compares that enum parameter with one member (`is`, `is not`, `==`, `!=` or a `match` case): the callee "
                "picks a transition from its argument."
            ),
            (
                "The writer checks skip observers (analytics events, assertion records) and in-memory state "
                "assignments. Tests and generated files are always skipped."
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
            "switched-transition-call": RuleExample(
                scenario="switched-transition-call",
                title="A call picks the status and its nullable payload from one condition",
                outcome=ExampleOutcome.MATCH,
                files={"app/license_check.py": _SWITCHED_MATCH},
                focus_path="app/license_check.py",
                expected_count=1,
                public=True,
            ),
            "callee-chosen-transition": RuleExample(
                scenario="callee-chosen-transition",
                title="A writer takes any status and a nullable payload, then special-cases one status",
                outcome=ExampleOutcome.MATCH,
                files={"app/license_store.py": _GATED_MATCH},
                focus_path="app/license_store.py",
                expected_count=1,
                public=True,
            ),
            "named-gated-transition": RuleExample(
                scenario="callee-chosen-transition",
                title="The special-cased status is its own method with a required payload",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/license_store.py": _GATED_NO_MATCH},
                focus_path="app/license_store.py",
                expected_count=0,
                public=True,
            ),
            "branch-per-transition": RuleExample(
                scenario="switched-transition-call",
                title="Each outcome calls its own transition with only its payload",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/license_check.py": _SWITCHED_NO_MATCH},
                focus_path="app/license_check.py",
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
        raw_updates = tuple(_raw_updates(context))
        switched = tuple(call for call in context.nodes(ast.Call) if _switch_candidates(call))
        if not raw_updates and not switched:
            return []
        contracts = DeclaredContracts(context)
        diagnostics = self._switched_call_diagnostics(context, contracts, switched)
        reported: set[int] = set()
        for function, call, text in raw_updates:
            if id(function) in reported:
                continue
            emitted = self._update_diagnostics(context, function, call, text, contracts)
            if emitted is not None:
                reported.add(id(function))
                diagnostics.extend(emitted)
        return diagnostics

    def _update_diagnostics(
        self,
        context: PythonFileContext,
        function: Function,
        call: ast.Call,
        text: str,
        contracts: DeclaredContracts,
    ) -> list[Diagnostic] | None:
        open_candidate = _open_transition_candidate(function, call, contracts)
        gated_candidate = _gated_target_candidate(function, call, contracts)
        if open_candidate is None and gated_candidate is None:
            return None
        for statement in _parsed_updates(text):
            if open_candidate is not None and (column := _guarded_set_column(statement)) is not None:
                if context.suppressions.is_suppressed(function.lineno, self.code):
                    return []
                names = " and ".join(f"`{name}`" for name in open_candidate.parameters)
                return [
                    Diagnostic(
                        context.path,
                        function.lineno,
                        function.col_offset + 1,
                        self.code,
                        f"`{function.name}` takes {names}, all `{open_candidate.enum_name}`, and writes them as the "
                        f"target and source of `{column}` in one `UPDATE`, so every pair of members is a legal call. "
                        "Give each transition its own method with its source fixed, or type the target and "
                        "source as `Literal` subsets.",
                        severity=Severity.ERROR,
                    )
                ]
            if gated_candidate is not None and _sets_placeholder(statement):
                return self._gated_diagnostic(context, gated_candidate)
        return None

    def _gated_diagnostic(self, context: PythonFileContext, gated: _GatedTarget) -> list[Diagnostic]:
        function = gated.function
        if context.suppressions.is_suppressed(function.lineno, self.code):
            return []
        return [
            Diagnostic(
                context.path,
                function.lineno,
                function.col_offset + 1,
                self.code,
                f"`{function.name}` writes any `{gated.state}` with an optional `{gated.payload}` in one `UPDATE`, "
                f"then special-cases `{gated.member}`, so the caller picks the transition and every other "
                "status-payload pair is a legal call too. Give that transition its own method with a required "
                "payload, or type the target as a `Literal` subset.",
                severity=Severity.ERROR,
            )
        ]

    def _switched_call_diagnostics(
        self, context: PythonFileContext, contracts: DeclaredContracts, calls: tuple[ast.Call, ...]
    ) -> list[Diagnostic]:
        diagnostics: list[Diagnostic] = []
        for call in calls:
            switched = _switched_call(call, contracts)
            if switched is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            match call.func:
                case ast.Attribute(attr=callee):
                    pass
                case _:
                    callee = ast.unparse(call.func)
            diagnostics.append(
                Diagnostic(
                    context.path,
                    call.lineno,
                    call.col_offset + 1,
                    self.code,
                    f"`{callee}` gets `{switched.state}` and `{switched.payload}` from copies of one condition, so "
                    f"an edit to one copy can give a `{switched.enum}` the wrong payload. Branch on the condition once "
                    f"and make one call per outcome. Where you own `{callee}`, give each outcome its own method or type "
                    "that takes only its own payload.",
                    severity=Severity.ERROR,
                )
            )
        return diagnostics


def _switch_candidates(call: ast.Call) -> list[_Candidate]:
    switches = [argument for argument in _arguments(call) if isinstance(argument.value, ast.IfExp)]
    if len(switches) < _PAIR:
        return []
    candidates: list[_Candidate] = []
    for state in switches:
        if not isinstance(state.value, ast.IfExp) or _switch_owner(state.value) is None:
            continue
        test = ast.dump(state.value.test)
        partner = next(
            (
                other.label
                for other in switches
                if other is not state
                and isinstance(other.value, ast.IfExp)
                and ast.dump(other.value.test) == test
                and _has_none_branch(other.value)
            ),
            None,
        )
        if partner is not None:
            candidates.append(_Candidate(state.label, state.value, partner))
    return candidates


def _arguments(call: ast.Call) -> list[_Argument]:
    positional = [_Argument(f"argument {index + 1}", argument) for index, argument in enumerate(call.args)]
    return positional + [_Argument(keyword.arg, keyword.value) for keyword in call.keywords if keyword.arg is not None]


def _switched_call(call: ast.Call, contracts: DeclaredContracts) -> _SwitchedCall | None:
    for candidate in _switch_candidates(call):
        if (enum := _state_switch(candidate.state, contracts)) is not None:
            return _SwitchedCall(call, enum, candidate.label, candidate.partner)
    return None


def _switch_owner(switch: ast.IfExp) -> ast.Name | ast.Attribute | None:
    match switch.body, switch.orelse:
        case ast.Attribute(value=ast.Name() | ast.Attribute() as owner, attr=first), ast.Attribute(
            value=other, attr=second
        ) if first != second and ast.dump(owner) == ast.dump(other):
            return owner
        case _:
            return None


def _state_switch(switch: ast.IfExp, contracts: DeclaredContracts) -> str | None:
    if (owner := _switch_owner(switch)) is None or (enum := _closed_enum(owner, contracts)) is None:
        return None
    members = {branch.attr for branch in (switch.body, switch.orelse) if isinstance(branch, ast.Attribute)}
    if not _STATE_ENUM_NAME.search(enum.name) or not members <= class_enum_members(enum):
        return None
    return enum.name


def _has_none_branch(switch: ast.IfExp) -> bool:
    return any(isinstance(branch, ast.Constant) and branch.value is None for branch in (switch.body, switch.orelse))


def _open_transition_candidate(
    function: Function, execution: ast.Call, contracts: DeclaredContracts
) -> _OpenTransitionCandidate | None:
    bound = _bound_names(execution)
    for group in _state_groups(function, contracts):
        used = tuple(parameter for parameter in group if parameter.name in bound)
        if len(used) >= _PAIR and any(not parameter.collection for parameter in used):
            return _OpenTransitionCandidate(used[0].enum.name, tuple(item.name for item in used))
    return None


def _gated_target_candidate(
    function: Function, execution: ast.Call, contracts: DeclaredContracts
) -> _GatedTarget | None:
    bound = _bound_names(execution)
    states: list[_StateParameter] = []
    payloads: list[str] = []
    for argument in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs):
        if argument.arg in _RECEIVERS or argument.arg not in bound or argument.annotation is None:
            continue
        match argument.annotation:
            case ast.BinOp(op=ast.BitOr(), right=ast.Constant(value=None)):
                payloads.append(argument.arg)
            case ast.Name() | ast.Attribute():
                parameter = _state_parameter(argument, contracts)
                if parameter is not None and _STATE_ENUM_NAME.search(parameter.enum.name):
                    states.append(parameter)
            case _:
                pass
    if len(states) != 1 or not payloads:
        return None
    state = states[0]
    member = _compared_member(function, state)
    return None if member is None else _GatedTarget(function, state.name, member, payloads[0])


def _compared_member(function: Function, state: _StateParameter) -> str | None:
    members = class_enum_members(state.enum)
    for node in walk_ast(function):
        for value in _compared_values(node, state.name):
            match value:
                case ast.Attribute(value=ast.Name(id=owner), attr=member) if (
                    owner == state.enum.name and member in members
                ):
                    return f"{owner}.{member}"
                case _:
                    pass
    return None


def _compared_values(node: ast.AST, name: str) -> list[ast.expr]:
    match node:
        case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot() | ast.Eq() | ast.NotEq()], comparators=[right]):
            for operand, member in ((left, right), (right, left)):
                if isinstance(operand, ast.Name) and operand.id == name:
                    return [member]
        case ast.Match(subject=ast.Name(id=subject), cases=cases) if subject == name:
            return [case.pattern.value for case in cases if isinstance(case.pattern, ast.MatchValue)]
        case _:
            pass
    return []


def _sets_placeholder(statement: exp.Expr) -> bool:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parse only files with writers.

    return any(
        isinstance(sql_child(assignment, "this"), exp.Column)
        and isinstance(sql_child(assignment, "expression"), exp.Placeholder)
        for assignment in sql_children(statement, "expressions")
    )


def _raw_updates(context: PythonFileContext) -> Iterator[tuple[Function, ast.Call, str]]:
    for call in context.nodes(ast.Call):
        if not isinstance(call.func, ast.Attribute) or call.func.attr not in _EXECUTIONS or not call.args:
            continue
        function = query_owner(call, context).method
        text = _sql_text(call.args[0])
        if function is None or text is None or "UPDATE" not in text.upper():
            continue
        yield function, call, text


def _parsed_updates(text: str) -> Iterator[exp.Update]:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parse only files with state-transition writers.
    from sqlglot.errors import SqlglotError  # ruff: ignore[import-outside-top-level] -- parse only files with state-transition writers.

    from sarj_python_lint.rules._postgres import parse_postgres  # ruff: ignore[import-outside-top-level] -- parse only files with state-transition writers.

    try:
        statements = parse_postgres(_FORMAT_HOLE.sub(_HOLE, text))
    except SqlglotError, RecursionError:
        return
    yield from (statement for statement in statements if type(statement) is exp.Update)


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
            enum = _closed_enum(annotation, contracts)
        case _:
            return None
    return _StateParameter(argument.arg, enum, collection) if enum is not None else None


def _closed_enum(expression: ast.Name | ast.Attribute, contracts: DeclaredContracts) -> ast.ClassDef | None:
    declared = contracts.class_type(expression)
    if declared is None or len(declared.declaration.bases) != 1:
        return None
    enum = declared.declaration
    if stdlib_enum_base(
        enum.bases[0], contracts.imports_for(declared.unit)
    ) not in _ENUM_BASES or not class_enum_members(enum):
        return None
    return enum


def _guarded_set_column(statement: exp.Expr) -> str | None:
    from sqlglot import exp  # ruff: ignore[import-outside-top-level] -- parse only files with writers.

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
    arguments = [
        *(parameters.elts if (parameters := template_parameters(execution.args[0])) is not None else ()),
        *execution.args[1:],
        *(keyword.value for keyword in execution.keywords if keyword.arg != "query"),
    ]
    return frozenset(node.id for argument in arguments for node in walk_ast(argument) if isinstance(node, ast.Name))
