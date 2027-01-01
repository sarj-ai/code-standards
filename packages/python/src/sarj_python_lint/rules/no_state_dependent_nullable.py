from __future__ import annotations

import ast
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._pydantic_strictness import single_non_none
from sarj_python_lint.rules._repeated_presence_guards import repeated_presence_guards
from sarj_python_lint.rules._state_machine_ast import scope_expressions, scope_statements, statement_blocks
from sarj_python_lint.rules._tag_dependent_constructions import tag_dependent_records


if TYPE_CHECKING:
    from collections.abc import Iterator, Set as AbstractSet

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._repeated_presence_guards import PresenceGuard


_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_TYPING = frozenset({"typing", "typing_extensions"})
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_MIN_LITERAL_STATES = 2
_ENUM = "from enum import StrEnum\n\nclass Status(StrEnum):\n    PENDING = 'pending'\n    READY = 'ready'\n\n"
_ROW = (
    "from typing import Self\n\nfrom pydantic import BaseModel, model_validator\n\n"
    "class Report(BaseModel):\n    status: Status\n    url: str | None = None\n\n"
    "    @model_validator(mode='after')\n    def check_url(self) -> Self:\n"
    "        if (self.status is Status.READY) != (self.url is not None):\n"
    "            raise ValueError('only a ready report has a URL')\n        return self\n\n"
)
_MATCH = (
    _ENUM + _ROW + "def link(report: Report) -> str:\n    if report.status is not Status.READY or report.url is None:\n"
    "        raise ValueError('not ready')\n    return report.url\n"
)
_NO_MATCH = (
    _ENUM + "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Pending:\n    pass\n\n"
    "@dataclass(frozen=True)\nclass Ready:\n    url: str\n\n"
    "def link(report: Pending | Ready) -> str:\n    match report:\n        case Ready(url=url):\n            return url\n"
    "        case Pending():\n            raise ValueError('not ready')\n"
)
_CONSTRUCTED = (
    _ENUM + "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Export:\n    status: Status\n"
    "    url: str | None = None\n\n"
    "def export(data: bytes) -> Export:\n    if not data:\n        return Export(Status.PENDING)\n"
    "    return Export(Status.READY, 'https://files.example/export')\n"
)
_CONSTRUCTED_INDEPENDENT = (
    _ENUM + "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Export:\n    status: Status\n"
    "    size: int | None = None\n\n"
    "def export(data: bytes | None) -> Export:\n    if data is None:\n        return Export(Status.PENDING)\n"
    "    if len(data) < 10:\n        return Export(Status.PENDING, len(data))\n    return Export(Status.READY, len(data))\n\n"
    "TABLE = {'a': Export(Status.READY, 1), 'b': Export(Status.PENDING)}\n"
)
_REPEATED = (
    "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass ChatContext:\n    session_id: str\n"
    "    user_id: str | None\n\n"
    "def deposit_owner(ctx: ChatContext) -> str:\n    if ctx.user_id is None:\n"
    "        raise ValueError('A deposit needs a signed-in customer')\n    return ctx.user_id\n\n"
    "def transfer_owner(ctx: ChatContext) -> str:\n    if ctx.user_id is None:\n"
    "        raise ValueError('A transfer needs a signed-in customer')\n    return ctx.user_id\n"
)
_CHECKED_RECORD = (
    "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass ChatContext:\n    session_id: str\n"
    "    user_id: str | None\n\n    @property\n    def customer_id(self) -> str:\n        if self.user_id is None:\n"
    "            raise ValueError('This chat needs a signed-in customer')\n        return self.user_id\n\n"
)
_ACCESSOR = (
    _CHECKED_RECORD + "def deposit_owner(ctx: ChatContext) -> str:\n    if ctx.user_id is None:\n"
    "        raise ValueError('A deposit needs a signed-in customer')\n    return ctx.user_id\n"
)
_ACCESSOR_READ = _CHECKED_RECORD + "def deposit_owner(ctx: ChatContext) -> str:\n    return ctx.customer_id\n"
_SIGNED_IN = (
    "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass SignedInContext:\n    session_id: str\n"
    "    user_id: str\n\n"
    "def deposit_owner(ctx: SignedInContext) -> str:\n    return ctx.user_id\n\n"
    "def transfer_owner(ctx: SignedInContext) -> str:\n    return ctx.user_id\n"
)


class _State(NamedTuple):
    receiver: str
    field: str
    members: str


class _Read(NamedTuple):
    receiver: str
    field: str


@dataclass(frozen=True, slots=True)
class _NoneRead:
    receiver: ast.expr
    field: str


@dataclass(frozen=True, slots=True)
class _CompareCandidate:
    receiver: ast.expr
    field: str
    operator: ast.cmpop
    right: ast.expr


class _Finding(NamedTuple):
    node: ast.stmt | ast.expr
    message: str


class _StateDomain(NamedTuple):
    literals: frozenset[str | int | bool]
    enum_members: bool


class _SelfAssign(NamedTuple):
    attr: str
    annotation: ast.expr | None
    value: ast.expr | None


class _StateMember(NamedTuple):
    key: str
    spelling: str


class _StatePayloadKey(NamedTuple):
    state: str
    payload: str


class _StateWrite(NamedTuple):
    attr: str
    member: _StateMember


class _PayloadWrite(NamedTuple):
    attr: str
    statement: ast.stmt
    value: ast.expr


class _TransitionWrite(NamedTuple):
    node: ast.stmt | ast.expr
    member: _StateMember


class _SelfWrites(NamedTuple):
    writes: Mapping[str, list[ast.expr]]
    mutated: frozenset[str]


class _BlockWrites(NamedTuple):
    states: tuple[_StateWrite, ...]
    payloads: tuple[_PayloadWrite, ...]


@final
class NoStateDependentNullable(ProjectRule):
    id = "no-state-dependent-nullable"
    code = "SARJ796"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Give a field that exists only in some states its own state type.",
        rationale="Code that branches on a status enum or phase attribute and then raises, checks `is not None` alongside the phase, or resets a sibling field on phase transition shows that the field only exists in specific states. Keeping it nullable on one flat object hides that invariant from the type checker, so every reader repeats the check or forgets it.",
        remediation="Model one type per state and put the field, non-nullable, only on the states that have it: frozen dataclasses joined by a union for in-process state, Pydantic models joined by `Field(discriminator=...)` for validated rows, built once where the row is read. A write input that must be in one state gets its own input type.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "A raising `or`-chain that rejects the wrong state or a missing field is often one function's precondition on two independent requirements, so it is reported only when the receiver's class, from its annotation or a `not isinstance(...)` term in the same chain, itself tests both fields in one `if` or `assert`. The guard compares `receiver.state` with `is`, `is not`, `==`, `!=`, `in` or `not in` against members of one first-party enum with a direct standard enum base, resolved through imports, or against members of a `Literal[...]` state attribute on `self`, a Pydantic model, or a dataclass. The receiver is a name or an attribute chain on a name, compared by its spelling, and must not be rebound inside the guarded block.",
            "Seven shapes are reported: five raising/asserting guards on any receiver (`or`-chain with negative state and `is None`, `and`-chain with positive state and `is None`, nested `if field is None: raise` or `assert field is not None` inside a positive `if`/`match` on state, and an early-exit negative state guard clause followed by `if field is None: raise` or `assert field is not None` in the same block), plus two stateful-class shapes on `self` when `self.<state>` is mutated across methods: a positive conjunction combining `self.<state>` with `self.<payload> is not None`, and a phase transition that resets `self.<payload>` to `None` (or `''`) for one state while another transition populates it for a different state.",
            "A None check on a non-`self` receiver that returns, continues or falls back to a default is not reported, because a filter cannot be told apart from a broken invariant. Immutable config attributes on `self` that are never mutated after `__init__`, Pydantic validator methods, tests and generated files are skipped.",
            "Construction evidence is reported on the class: a dataclass or direct `BaseModel`/`NamedTuple` record whose two or more constructions in the same module (by class name, or `cls(...)` in its own methods; at least one inside a function, so tables of module-level constants are skipped) all pass one tag field as `Enum.MEMBER` with at least two members, and pass a field annotated with `None` or defaulting to a placeholder (None, '', 0, -1, an empty collection) a real value only for members that never omit it. Calls unpacking `*args`/`**kwargs` skip the class; positional arguments are bound only for classes without other bases; constructions in other modules are not seen. A field is not reported when another field takes a constant (a literal, an upper-case name or an enum member) in every construction and that constant alone fixes the tag, because such a catalog record may key the field on that constant rather than on the tag.",
            "A directly forwarded parameter does not establish a required field for an enum or boolean tag when its annotation is a top-level `|` union or an import-resolved `Optional` or `Union` from `typing` or `typing_extensions` with both a None member and another type. Quoted annotations and type aliases are not expanded. This applies only when the factory body consists of an optional docstring and a return of the constructor call, and the parameter name appears exactly once in the call. Other expressions and multi-statement factories may still supply None.",
            "Keyword-only constructions that pass a `bool` tag as both `True` and `False` warn when two or more nullable fields are always supplied together for one value and always explicitly None or omitted with a None default for the other. Project-indexed producer findings from SARJ510 take precedence at the same class; SARJ571 covers nullable outcomes and SARJ744 covers a flag explicitly derived from a single sibling's presence.",
            "Warns when two or more functions of the project reject the same nullable field of a record parameter with a built-in `ValueError`, `TypeError`, `RuntimeError`, `LookupError` or `AssertionError`, or an `assert`, because every reader then depends on a state the type does not name. The guard must be a statement of the function body that no earlier return can skip, alone or as an `or` term (`and` in an `assert`), and the parameter must be annotated with a project class that declares the field itself. A guard that raises another exception class is read as an expected outcome. One such guard is enough when the class itself has a property or method without arguments that only rejects None in that field and returns it: the warning then names that member. Settings classes, inherited fields, rebound parameters and records held in locals or on `self` are not reported.",
        ),
        examples={
            "status-guarded-none-check": RuleExample(
                scenario="state-dependent-field",
                title="A reader raises when the ready report has no URL",
                outcome=ExampleOutcome.MATCH,
                files={"app/reports.py": _MATCH},
                focus_path="app/reports.py",
                expected_count=1,
                public=True,
            ),
            "field-passed-only-for-one-state": RuleExample(
                scenario="constructed-state-field",
                title="Only constructions with the READY state pass a URL",
                outcome=ExampleOutcome.MATCH,
                files={"app/exports.py": _CONSTRUCTED},
                focus_path="app/exports.py",
                expected_count=1,
                public=True,
            ),
            "field-independent-of-state": RuleExample(
                scenario="constructed-state-field",
                title="A size passed and omitted for the same state, and a module-level table",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/exports.py": _CONSTRUCTED_INDEPENDENT},
                focus_path="app/exports.py",
                expected_count=0,
                public=True,
            ),
            "repeated-presence-guard": RuleExample(
                scenario="required-by-every-reader",
                title="Two functions each refuse a context without a user",
                outcome=ExampleOutcome.MATCH,
                files={"app/contexts.py": _REPEATED},
                focus_path="app/contexts.py",
                expected_count=2,
                public=True,
            ),
            "repeated-accessor": RuleExample(
                scenario="checked-by-the-record",
                title="A function checks what the context's own property already checks",
                outcome=ExampleOutcome.MATCH,
                files={"app/contexts.py": _ACCESSOR},
                focus_path="app/contexts.py",
                expected_count=1,
                public=True,
            ),
            "accessor-read": RuleExample(
                scenario="checked-by-the-record",
                title="The function reads the context's property",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/contexts.py": _ACCESSOR_READ},
                focus_path="app/contexts.py",
                expected_count=0,
                public=True,
            ),
            "required-field": RuleExample(
                scenario="required-by-every-reader",
                title="A signed-in context always has its user",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/contexts.py": _SIGNED_IN},
                focus_path="app/contexts.py",
                expected_count=0,
                public=True,
            ),
            "state-variants": RuleExample(
                scenario="state-dependent-field",
                title="Only the ready variant has a URL",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/reports.py": _NO_MATCH},
                focus_path="app/reports.py",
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
        contracts = DeclaredContracts(context)
        found: dict[ast.stmt | ast.expr, _Finding] = {}
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if not _is_pydantic_validator(function, context):
                for finding in _checks(function.body, contracts, context):
                    found.setdefault(finding.node, finding)
        for cls in context.nodes(ast.ClassDef):
            for finding in _class_checks(cls, contracts, context):
                found.setdefault(finding.node, finding)
        diagnostics = [
            Diagnostic(
                context.path,
                finding.node.lineno,
                finding.node.col_offset + 1,
                self.code,
                finding.message,
                severity=Severity.ERROR,
            )
            for finding in sorted(found.values(), key=lambda item: (item.node.lineno, item.node.col_offset))
            if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
        ]
        diagnostics.extend(
            Diagnostic(
                context.path,
                record.cls.lineno,
                record.cls.col_offset + 1,
                self.code,
                record.message,
                severity=record.severity,
            )
            for record in tag_dependent_records(context.tree, context)
            if not context.suppressions.is_suppressed(record.cls.lineno, self.code)
        )
        diagnostics.extend(self._repeated(context, contracts, reported=frozenset(found)))
        return diagnostics

    def _repeated(
        self, context: PythonFileContext, contracts: DeclaredContracts, *, reported: AbstractSet[ast.AST]
    ) -> Iterator[Diagnostic]:
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            for guard in repeated_presence_guards(function, contracts):
                if guard.node in reported or context.suppressions.is_suppressed(guard.node.lineno, self.code):
                    continue
                yield Diagnostic(
                    context.path,
                    guard.node.lineno,
                    guard.node.col_offset + 1,
                    self.code,
                    _repeated_message(guard),
                    severity=Severity.WARNING,
                )


def _is_pydantic_validator(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return any(context.imports.resolved_symbol(_callee(item), sources=_PYDANTIC) for item in function.decorator_list)


def _required_message(receiver: str, field: str, state: str, members: str) -> str:
    return (
        f"`{receiver}.{field}` is required when `{receiver}.{state}` is "
        f"{members}, but its type allows None. Give each state its own type with `{field}` "
        "required where it exists: frozen dataclasses for in-process state, Pydantic variants with "
        "`Field(discriminator=...)` for rows, or a dedicated input type for a write."
    )


def _repeated_message(guard: PresenceGuard) -> str:
    if guard.accessor is not None:
        return (
            f"`{guard.record}.{guard.accessor}` already returns `{guard.field}` or raises when it is None. Read it "
            "instead of checking the field again."
        )
    return (
        f"`{guard.record}.{guard.field}` may be None, yet this function and at least one other raise when it is. "
        f"Check it once where the `{guard.record}` is made, and take a type whose `{guard.field}` is required, or "
        f"the `{guard.field}` value itself, so a caller without one fails type checking."
    )


def _callee(decorator: ast.expr) -> ast.expr:
    match decorator:
        case ast.Call(func=func):
            return func
        case _:
            return decorator


_EXITS = (ast.Return, ast.Raise, ast.Continue, ast.Break)


def _checks(body: list[ast.stmt], contracts: DeclaredContracts, context: PythonFileContext) -> Iterator[_Finding]:
    for block in statement_blocks(body):
        yield from _block_checks(block, contracts, context)


def _block_checks(
    block: Sequence[ast.stmt], contracts: DeclaredContracts, context: PythonFileContext
) -> Iterator[_Finding]:
    for index, statement in enumerate(block):
        match statement:
            case ast.If():
                yield from _if_statement_checks(statement, block[index + 1 :], contracts, context)
            case ast.Match(subject=ast.Attribute(value=receiver, attr=field), cases=cases) if _receiver(receiver):
                yield from _match_checks(receiver, field, cases, contracts, context)
            case _:
                pass


def _if_statement_checks(
    statement: ast.If, remaining: Sequence[ast.stmt], contracts: DeclaredContracts, context: PythonFileContext
) -> Iterator[_Finding]:
    yield from _chain(statement, contracts, context)
    for term in _terms(statement.test, ast.And):
        if (state := _state_test(term, contracts, context, positive=True)) and not _rebinds(
            statement.body, state.receiver
        ):
            yield from _presence(statement.body, state)
    if not statement.orelse and _terminates(statement.body):
        yield from _guard_clause_checks(
            statement.test, remaining, contracts, context, is_raise_guard=_raises(statement.body)
        )


def _guard_clause_checks(
    test: ast.expr,
    remaining: Sequence[ast.stmt],
    contracts: DeclaredContracts,
    context: PythonFileContext,
    *,
    is_raise_guard: bool,
) -> Iterator[_Finding]:
    if not remaining:
        return
    for term in _terms(test, ast.Or):
        state = _state_test(term, contracts, context, positive=False)
        if state is None:
            continue
        safe_tail = _until_rebound(remaining, state.receiver)
        if not safe_tail:
            continue
        for finding in _presence(safe_tail, state):
            if not is_raise_guard or _tied([term], state, finding, contracts):
                yield finding


def _until_rebound(statements: Sequence[ast.stmt], receiver: str) -> list[ast.stmt]:
    collected: list[ast.stmt] = []
    for stmt in statements:
        if _rebinds([stmt], receiver):
            break
        collected.append(stmt)
    return collected


def _terminates(body: Sequence[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], _EXITS)


def _match_checks(
    receiver: ast.expr,
    field: str,
    cases: Sequence[ast.match_case],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> Iterator[_Finding]:
    receiver_text = ast.unparse(receiver)
    literals = _receiver_literal_domain(receiver, field, contracts, context)
    for case in cases:
        members = _enum_or_literal_patterns(case.pattern, contracts, literals)
        if members and not _rebinds(case.body, receiver_text):
            yield from _presence(case.body, _State(receiver_text, field, members))


def _chain(statement: ast.If, contracts: DeclaredContracts, context: PythonFileContext) -> Iterator[_Finding]:
    if not _raises(statement.body):
        return
    for operator, positive in ((ast.Or, False), (ast.And, True)):
        terms = _terms(statement.test, operator)
        states = [state for term in terms if (state := _state_test(term, contracts, context, positive=positive))]
        for state in states if len(terms) > 1 else ():
            yield from _chain_findings(terms, state, contracts, positive=positive)


def _chain_findings(
    terms: Sequence[ast.expr], state: _State, contracts: DeclaredContracts, *, positive: bool
) -> Iterator[_Finding]:
    for finding in _sibling_checks(terms, state, is_none=True):
        if positive or _tied(terms, state, finding, contracts):
            yield finding


def _tied(terms: Sequence[ast.expr], state: _State, finding: _Finding, contracts: DeclaredContracts) -> bool:
    if not isinstance(finding.node, ast.expr):
        return False
    extracted = _none_test_expr(finding.node, is_none=True) or _none_test_expr(finding.node, is_none=False)
    if extracted is None:
        return False
    model = _narrowed_class(terms, state.receiver, contracts) or (
        contracts.value(extracted.receiver) if isinstance(extracted.receiver, ast.Name) else None
    )
    return model is not None and _tests_together(model.declaration, {state.field, extracted.field})


def _tests_together(cls: ast.ClassDef, fields: set[str]) -> bool:
    return any(fields <= _self_fields(node.test) for node in walk_ast(cls) if isinstance(node, ast.If | ast.Assert))


def _narrowed_class(terms: Sequence[ast.expr], receiver: str, contracts: DeclaredContracts) -> DeclaredClass | None:
    for term in terms:
        match term:
            case ast.UnaryOp(
                op=ast.Not(), operand=ast.Call(func=ast.Name(id="isinstance"), args=[subject, ast.Name() as owner])
            ) if ast.unparse(subject) == receiver:
                return contracts.class_type(owner)
            case _:
                pass
    return None


def _self_fields(test: ast.expr) -> set[str]:
    return {
        node.attr
        for node in walk_ast(test)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
    }


def _presence(body: Sequence[ast.stmt], state: _State) -> Iterator[_Finding]:
    for statement in scope_statements(body):
        match statement:
            case ast.If(test=test, body=inner) if _raises(inner):
                yield from _sibling_checks(_terms(test, ast.Or), state, is_none=True)
            case ast.Assert(test=test):
                yield from _sibling_checks(_terms(test, ast.And), state, is_none=False)
            case _:
                pass


def _sibling_checks(tests: Sequence[ast.expr], state: _State, *, is_none: bool) -> Iterator[_Finding]:
    for test in tests:
        read = _none_test(test, is_none=is_none)
        if read is not None and read.receiver == state.receiver and read.field != state.field:
            yield _Finding(test, _required_message(state.receiver, read.field, state.field, state.members))


def _terms(test: ast.expr, operator: type[ast.boolop]) -> list[ast.expr]:
    match test:
        case ast.BoolOp(op=op, values=values) if isinstance(op, operator):
            return list(values)
        case _:
            return [test]


def _raises(body: Sequence[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], ast.Raise)


def _receiver(node: ast.expr) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name)


def _rebinds(body: Sequence[ast.stmt], receiver: str) -> bool:
    root = receiver.split(".", 1)[0]
    return any(
        isinstance(node, ast.Name) and node.id == root and isinstance(node.ctx, ast.Store)
        for statement in body
        for node in walk_ast(statement)
    )


def _state_compare_candidates(node: ast.expr) -> list[_CompareCandidate]:
    match node:
        case ast.Compare(left=left, ops=[operator], comparators=[right]):
            pass
        case _:
            return []
    candidates: list[_CompareCandidate] = []
    match left:
        case ast.Attribute(value=receiver, attr=field) if _receiver(receiver):
            candidates.append(_CompareCandidate(receiver, field, operator, right))
        case _:
            pass
    if isinstance(operator, (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
        match right:
            case ast.Attribute(value=receiver, attr=field) if _receiver(receiver):
                candidates.append(_CompareCandidate(receiver, field, operator, left))
            case _:
                pass
    return candidates


def _state_test(
    node: ast.expr, contracts: DeclaredContracts, context: PythonFileContext, *, positive: bool
) -> _State | None:
    for candidate in _state_compare_candidates(node):
        members = _comparison_members(candidate.operator, candidate.right, context, positive=positive)
        if not members:
            continue
        if all(_enum_member(member, contracts) for member in members):
            return _State(ast.unparse(candidate.receiver), candidate.field, _spelled(members))
        literals = _receiver_literal_domain(candidate.receiver, candidate.field, contracts, context)
        if literals and all(
            isinstance(member, ast.Constant) and isinstance(member.value, (str, int, bool)) and member.value in literals
            for member in members
        ):
            return _State(ast.unparse(candidate.receiver), candidate.field, _spelled(members))
    return None


def _comparison_members(
    operator: ast.cmpop, right: ast.expr, context: PythonFileContext, *, positive: bool
) -> list[ast.expr] | None:
    match operator:
        case ast.In() if positive:
            return _membership_elements(right, context)
        case ast.NotIn() if not positive:
            return _membership_elements(right, context)
        case ast.Is() | ast.Eq() if positive:
            return [right]
        case ast.IsNot() | ast.NotEq() if not positive:
            return [right]
        case _:
            return None


def _membership_elements(right: ast.expr, context: PythonFileContext) -> list[ast.expr] | None:
    match right:
        case ast.Set(elts=members) | ast.Tuple(elts=members) | ast.List(elts=members) if members:
            return members
        case ast.Call(
            func=ast.Name(id="frozenset"),
            args=[ast.Set(elts=members) | ast.Tuple(elts=members) | ast.List(elts=members)],
            keywords=[],
        ) if members and context.imports.builtin_is_unshadowed("frozenset"):
            return members
        case _:
            return None


def _receiver_literal_domain(
    receiver: ast.expr, field: str, contracts: DeclaredContracts, context: PythonFileContext
) -> frozenset[str | int | bool]:
    if (cls_decl := _resolve_receiver_class(receiver, contracts, context)) is None:
        return frozenset()
    cls_node, owner_context_imports = cls_decl
    if (ann := _class_annotations(cls_node).get(field)) is None:
        return frozenset()
    literals = _literal_values_with_imports(ann, owner_context_imports)
    return literals if len(literals) >= _MIN_LITERAL_STATES else frozenset()


def _resolve_receiver_class(
    receiver: ast.expr, contracts: DeclaredContracts, context: PythonFileContext
) -> tuple[ast.ClassDef, object] | None:
    if (declared := contracts.value(receiver)) is not None:
        return declared.declaration, contracts.imports_for(declared.unit)
    if not isinstance(receiver, ast.Name):
        return None
    if (ann := _local_name_annotation(receiver, context)) is None:
        return None
    if (type_name := _single_annotation_type_name(ann, context.imports)) is None or context.tree is None:
        return None
    if (local_cls := _find_class_in_tree(context.tree, type_name)) is not None:
        return local_cls, context.imports
    return _project_class_by_annotation(ann, contracts)


def _find_class_in_tree(tree: ast.Module, name: str) -> ast.ClassDef | None:
    return next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == name), None)


def _project_class_by_annotation(ann: ast.expr, contracts: DeclaredContracts) -> tuple[ast.ClassDef, object] | None:
    if contracts.unit is None or (summary := contracts.project.class_for(contracts.unit, ann)) is None:
        return None
    provider = contracts.project.source_unit(summary.symbol.module)
    if provider is None or provider.tree is None:
        return None
    if (found := _find_class_in_tree(provider.tree, summary.symbol.name)) is None:
        return None
    return found, contracts.imports_for(provider)


def _local_name_annotation(name_node: ast.Name, context: PythonFileContext) -> ast.expr | None:
    current: ast.AST | None = context.parents.get(name_node)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for arg in (*current.args.posonlyargs, *current.args.args, *current.args.kwonlyargs):
                if arg.arg == name_node.id and arg.annotation is not None:
                    return arg.annotation
            for stmt in current.body:
                if (
                    isinstance(stmt, ast.AnnAssign)
                    and isinstance(stmt.target, ast.Name)
                    and stmt.target.id == name_node.id
                ):
                    return stmt.annotation
            return None
        current = context.parents.get(current)
    return None


def _single_annotation_type_name(annotation: ast.expr, imports: ImportIndex) -> str | None:
    match annotation:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            parts = [p for p in (left, right) if not is_none(p)]
            return _single_annotation_type_name(parts[0], imports) if len(parts) == 1 else None
        case ast.Subscript(value=value, slice=slice_node):
            symbol = imports.resolved_symbol(value, sources=_TYPING)
            if symbol == "Optional":
                return _single_annotation_type_name(slice_node, imports)
            if symbol == "Union":
                inner = single_non_none(slice_node)
                return _single_annotation_type_name(inner, imports) if inner is not None else None
            if symbol == "Annotated" and (elements := _slice_elements(slice_node)):
                return _single_annotation_type_name(elements[0], imports)
            return None
        case _:
            return None


def _literal_values_with_imports(annotation: ast.expr, imports: object) -> frozenset[str | int | bool]:
    from sarj_python_lint.rules._imports import ImportIndex  # ruff: ignore[import-outside-top-level] -- type-narrow dynamic import index.

    if not isinstance(imports, ImportIndex):
        return frozenset()
    match annotation:
        case ast.Subscript(value=value, slice=slice_node) if (
            imports.resolved_symbol(value, sources=_TYPING) == "Literal"
        ):
            pass
        case _:
            return frozenset()
    elements = _slice_elements(slice_node)
    values: set[str | int | bool] = set()
    for element in elements:
        match element:
            case ast.Constant(value=str() | int() | bool() as val):
                values.add(val)
            case _:
                return frozenset()
    return frozenset(values)


def _none_test_expr(node: ast.expr, *, is_none: bool) -> _NoneRead | None:
    match node:
        case (
            ast.Compare(left=subject, ops=[ast.Is() | ast.IsNot() as operator], comparators=[ast.Constant(value=None)])
            | ast.Compare(
                left=ast.Constant(value=None), ops=[ast.Is() | ast.IsNot() as operator], comparators=[subject]
            )
        ):
            pass
        case _:
            return None
    if isinstance(operator, ast.Is) is not is_none:
        return None
    match subject:
        case (
            ast.NamedExpr(value=ast.Attribute(value=receiver, attr=field)) | ast.Attribute(value=receiver, attr=field)
        ) if _receiver(receiver):
            return _NoneRead(receiver=receiver, field=field)
        case _:
            return None


def _none_test(node: ast.expr, *, is_none: bool) -> _Read | None:
    extracted = _none_test_expr(node, is_none=is_none)
    return _Read(ast.unparse(extracted.receiver), extracted.field) if extracted is not None else None


def _enum_or_literal_patterns(
    pattern: ast.pattern, contracts: DeclaredContracts, literals: frozenset[str | int | bool]
) -> str | None:
    match pattern:
        case ast.MatchOr(patterns=patterns):
            pass
        case _:
            patterns = [pattern]
    values = [item.value for item in patterns if isinstance(item, ast.MatchValue)]
    if len(values) != len(patterns):
        return None
    if all(_enum_member(value, contracts) for value in values):
        return _spelled(values)
    if literals and all(
        isinstance(value, ast.Constant) and isinstance(value.value, (str, int, bool)) and value.value in literals
        for value in values
    ):
        return _spelled(values)
    return None


def _spelled(members: Sequence[ast.expr]) -> str:
    return " or ".join(f"`{ast.unparse(member)}`" for member in members)


def _enum_member(node: ast.expr, contracts: DeclaredContracts) -> bool:
    match node:
        case ast.Attribute(value=ast.Name() | ast.Attribute() as owner, attr=member):
            pass
        case _:
            return False
    declared = contracts.class_type(owner)
    if declared is None or len(declared.declaration.bases) != 1:
        return False
    base = stdlib_enum_base(declared.declaration.bases[0], contracts.imports_for(declared.unit))
    return base in _ENUM_BASES and member in class_enum_members(declared.declaration)


def _class_checks(cls: ast.ClassDef, contracts: DeclaredContracts, context: PythonFileContext) -> Iterator[_Finding]:
    methods = [
        item
        for item in cls.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _is_pydantic_validator(item, context)
    ]
    if not methods:
        return
    state_domains = _state_domains(cls, methods, contracts, context)
    if not state_domains:
        return
    nullable_fields = _nullable_self_fields(cls, methods, set(state_domains), context)
    if not nullable_fields:
        return
    for method in methods:
        yield from _self_conjunction_checks(method.body, state_domains, nullable_fields, contracts, context)
    yield from _phase_transition_resets(methods, state_domains, nullable_fields, contracts)


def _state_domains(
    cls: ast.ClassDef,
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> dict[str, _StateDomain]:
    annotations = _class_annotations(cls)
    collected = _collect_self_writes(methods, annotations)
    domains: dict[str, _StateDomain] = {}
    for attr in collected.mutated:
        domain = _infer_state_domain(annotations.get(attr), collected.writes.get(attr, []), contracts, context)
        if domain is not None:
            domains[attr] = domain
    return domains


def _class_annotations(cls: ast.ClassDef) -> dict[str, ast.expr]:
    annotations: dict[str, ast.expr] = {}
    for statement in cls.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation):
                annotations[name] = annotation
            case _:
                pass
    return annotations


def _collect_self_writes(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef], annotations: dict[str, ast.expr]
) -> _SelfWrites:
    writes: dict[str, list[ast.expr]] = {}
    mutated: set[str] = set()
    for method in methods:
        is_mutator = method.name != "__init__"
        for assigned in _method_self_assignments(method):
            if assigned.annotation is not None:
                annotations.setdefault(assigned.attr, assigned.annotation)
            if assigned.value is not None:
                writes.setdefault(assigned.attr, []).append(assigned.value)
                if is_mutator:
                    mutated.add(assigned.attr)
    return _SelfWrites(writes, frozenset(mutated))


def _infer_state_domain(
    annotation: ast.expr | None,
    values: Sequence[ast.expr],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> _StateDomain | None:
    if any(_enum_member(val, contracts) for val in values) or (
        annotation is not None and _is_enum_type(annotation, contracts)
    ):
        return _StateDomain(literals=frozenset(), enum_members=True)
    literals: frozenset[str | int | bool] = (
        _literal_values(annotation, context) if annotation is not None else frozenset()
    )
    if len(literals) >= _MIN_LITERAL_STATES:
        return _StateDomain(literals=literals, enum_members=False)
    return None


def _nullable_self_fields(
    cls: ast.ClassDef,
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    state_attrs: set[str],
    context: PythonFileContext,
) -> dict[str, str]:
    nullable = {
        name: "none"
        for name, annotation in _class_annotations(cls).items()
        if name not in state_attrs and _allows_none(annotation, context)
    }
    for method in methods:
        if method.name == "__init__":
            _record_init_nullables(method, state_attrs, nullable, context)
    return nullable


def _record_init_nullables(
    method: ast.FunctionDef | ast.AsyncFunctionDef,
    state_attrs: AbstractSet[str],
    nullable: dict[str, str],
    context: PythonFileContext,
) -> None:
    for assigned in _method_self_assignments(method):
        if assigned.attr in state_attrs:
            continue
        is_none_default = assigned.value is not None and is_none(assigned.value)
        is_nullable_ann = assigned.annotation is not None and _allows_none(assigned.annotation, context)
        if is_none_default or is_nullable_ann:
            nullable[assigned.attr] = "none"
        elif assigned.value is not None and _is_empty_str_const(assigned.value):
            nullable.setdefault(assigned.attr, "empty_str")


def _method_self_assignments(method: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[_SelfAssign]:
    for statement in scope_statements(method.body):
        yield from _self_assignments(statement)


def _self_conjunction_checks(
    body: Sequence[ast.stmt],
    state_domains: Mapping[str, _StateDomain],
    nullable_fields: Mapping[str, str],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> Iterator[_Finding]:
    for expr in scope_expressions(body):
        match expr:
            case ast.BoolOp(op=ast.And(), values=terms):
                yield from _conjunction_findings(terms, state_domains, nullable_fields, contracts, context)
            case _:
                pass


def _conjunction_findings(
    terms: Sequence[ast.expr],
    state_domains: Mapping[str, _StateDomain],
    nullable_fields: Mapping[str, str],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> Iterator[_Finding]:
    states = [state for term in terms if (state := _self_state_test(term, state_domains, contracts, context))]
    for state in states:
        yield from _conjunction_payload_hits(terms, state, nullable_fields)


def _conjunction_payload_hits(
    terms: Sequence[ast.expr], state: _State, nullable_fields: Mapping[str, str]
) -> Iterator[_Finding]:
    for term in terms:
        read = _none_test(term, is_none=False)
        if read is not None and read.receiver == "self" and read.field != state.field and read.field in nullable_fields:
            yield _Finding(term, _required_message("self", read.field, state.field, state.members))


def _phase_transition_resets(
    methods: Sequence[ast.FunctionDef | ast.AsyncFunctionDef],
    state_domains: Mapping[str, _StateDomain],
    nullable_fields: Mapping[str, str],
    contracts: DeclaredContracts,
) -> Iterator[_Finding]:
    resets: dict[_StatePayloadKey, list[_TransitionWrite]] = {}
    populates: dict[_StatePayloadKey, list[_TransitionWrite]] = {}
    for method in methods:
        is_init = method.name == "__init__"
        for block in statement_blocks(method.body):
            _record_block_transitions(
                block,
                is_init=is_init,
                state_domains=state_domains,
                nullable_fields=nullable_fields,
                contracts=contracts,
                resets=resets,
                populates=populates,
            )
    for key, reset_list in resets.items():
        yield from _transition_reset_findings(key, reset_list, populates.get(key, []))


def _transition_reset_findings(
    key: _StatePayloadKey, reset_list: Sequence[_TransitionWrite], pop_list: Sequence[_TransitionWrite]
) -> Iterator[_Finding]:
    if not pop_list:
        return
    pop_keys = {item.member.key for item in pop_list}
    for reset in reset_list:
        if reset.member.key in pop_keys:
            continue
        other_pops = list(dict.fromkeys(item.member.spelling for item in pop_list))
        yield _Finding(
            reset.node, _reset_message(key.payload, key.state, reset.member.spelling, " or ".join(other_pops))
        )


def _reset_message(field: str, state: str, reset_member: str, populated_members: str) -> str:
    return (
        f"`self.{field}` is cleared when `self.{state}` becomes {reset_member} and populated for "
        f"{populated_members}. Give each state its own type with `{field}` only on the states that carry it: "
        "frozen dataclasses joined by a union on `self._state` dispatched with exhaustive `match`."
    )


def _record_block_transitions(
    block: Sequence[ast.stmt],
    *,
    is_init: bool,
    state_domains: Mapping[str, _StateDomain],
    nullable_fields: Mapping[str, str],
    contracts: DeclaredContracts,
    resets: dict[_StatePayloadKey, list[_TransitionWrite]],
    populates: dict[_StatePayloadKey, list[_TransitionWrite]],
) -> None:
    extracted = _extract_block_writes(block, state_domains, nullable_fields, contracts)
    for state_write in extracted.states:
        for payload_write in extracted.payloads:
            _classify_transition_write(
                state_write,
                payload_write,
                is_init=is_init,
                sentinel=nullable_fields[payload_write.attr],
                resets=resets,
                populates=populates,
            )


def _extract_block_writes(
    block: Sequence[ast.stmt],
    state_domains: Mapping[str, _StateDomain],
    nullable_fields: Mapping[str, str],
    contracts: DeclaredContracts,
) -> _BlockWrites:
    state_writes: list[_StateWrite] = []
    payload_writes: list[_PayloadWrite] = []
    for statement in block:
        for assigned in _self_assignments(statement):
            if assigned.value is None:
                continue
            domain = state_domains.get(assigned.attr)
            if domain is not None:
                member = _state_member_value(assigned.value, domain, contracts)
                if member is not None:
                    state_writes.append(_StateWrite(assigned.attr, member))
            elif assigned.attr in nullable_fields:
                payload_writes.append(_PayloadWrite(assigned.attr, statement, assigned.value))
    return _BlockWrites(tuple(state_writes), tuple(payload_writes))


def _classify_transition_write(
    state_write: _StateWrite,
    payload_write: _PayloadWrite,
    *,
    is_init: bool,
    sentinel: str,
    resets: dict[_StatePayloadKey, list[_TransitionWrite]],
    populates: dict[_StatePayloadKey, list[_TransitionWrite]],
) -> None:
    is_clear = is_none(payload_write.value) or (sentinel == "empty_str" and _is_empty_str_const(payload_write.value))
    key = _StatePayloadKey(state_write.attr, payload_write.attr)
    write = _TransitionWrite(payload_write.statement, state_write.member)
    if is_clear:
        if not is_init:
            resets.setdefault(key, []).append(write)
    else:
        populates.setdefault(key, []).append(write)


def _self_assignments(statement: ast.stmt) -> Iterator[_SelfAssign]:
    match statement:
        case ast.Assign(targets=targets, value=value):
            for target in targets:
                match target:
                    case ast.Attribute(value=ast.Name(id="self"), attr=attr):
                        yield _SelfAssign(attr, None, value)
                    case _:
                        pass
        case ast.AnnAssign(
            target=ast.Attribute(value=ast.Name(id="self"), attr=attr), annotation=annotation, value=value
        ):
            yield _SelfAssign(attr, annotation, value)
        case _:
            pass


def _self_state_test(
    node: ast.expr,
    state_domains: Mapping[str, _StateDomain],
    contracts: DeclaredContracts,
    context: PythonFileContext,
) -> _State | None:
    for candidate in _state_compare_candidates(node):
        if not (
            isinstance(candidate.receiver, ast.Name)
            and candidate.receiver.id == "self"
            and candidate.field in state_domains
        ):
            continue
        domain = state_domains[candidate.field]
        members = _comparison_members(candidate.operator, candidate.right, context, positive=True)
        if not members:
            continue
        if all(_state_member_value(member, domain, contracts) is not None for member in members):
            return _State("self", candidate.field, _spelled(members))
    return None


def _state_member_value(node: ast.expr, domain: _StateDomain, contracts: DeclaredContracts) -> _StateMember | None:
    if domain.enum_members and _enum_member(node, contracts):
        return _StateMember(spelled := ast.unparse(node), f"`{spelled}`")
    match node:
        case ast.Constant(value=str() | int() | bool() as val) if val in domain.literals:
            return _StateMember(repr(val), f"`{ast.unparse(node)}`")
        case _:
            return None


def _is_enum_type(annotation: ast.expr, contracts: DeclaredContracts) -> bool:
    declared = contracts.class_type(annotation)
    if declared is None or len(declared.declaration.bases) != 1:
        return False
    base = stdlib_enum_base(declared.declaration.bases[0], contracts.imports_for(declared.unit))
    return base in _ENUM_BASES


def _literal_values(annotation: ast.expr, context: PythonFileContext) -> frozenset[str | int | bool]:
    match annotation:
        case ast.Subscript(value=value, slice=slice_node) if (
            context.imports.resolved_symbol(value, sources=_TYPING) == "Literal"
        ):
            pass
        case _:
            return frozenset()
    elements = _slice_elements(slice_node)
    values: set[str | int | bool] = set()
    for element in elements:
        match element:
            case ast.Constant(value=str() | int() | bool() as val):
                values.add(val)
            case _:
                return frozenset()
    return frozenset(values)


def _allows_none(annotation: ast.expr, context: PythonFileContext) -> bool:
    match annotation:
        case ast.Constant(value=None):
            return True
        case ast.BinOp(op=ast.BitOr(), left=left, right=right):
            return _allows_none(left, context) or _allows_none(right, context)
        case ast.Subscript(value=value, slice=slice_node):
            symbol = context.imports.resolved_symbol(value, sources=_TYPING)
            if symbol == "Optional":
                return True
            if symbol == "Union":
                return any(_allows_none(member, context) for member in _slice_elements(slice_node))
            if symbol == "Annotated" and (elements := _slice_elements(slice_node)):
                return _allows_none(elements[0], context)
            return False
        case _:
            return False


def _slice_elements(slice_node: ast.expr) -> list[ast.expr]:
    match slice_node:
        case ast.Tuple(elts=elements):
            return elements
        case _:
            return [slice_node]


def _is_empty_str_const(node: ast.expr) -> bool:
    match node:
        case ast.Constant(value=""):
            return True
        case _:
            return False
