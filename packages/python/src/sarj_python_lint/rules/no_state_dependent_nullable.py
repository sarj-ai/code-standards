from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_names import is_none
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator

    from sarj_python_lint._file_context import PythonFileContext


_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_TYPING = frozenset({"typing", "typing_extensions"})
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_MIN_LITERAL_STATES = 2
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
_ENUM = "from enum import StrEnum\n\nclass Status(StrEnum):\n    PENDING = 'pending'\n    READY = 'ready'\n\n"
_ROW = "from dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Report:\n    status: Status\n    url: str | None\n\n"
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


class _State(NamedTuple):
    receiver: str
    field: str
    members: str


class _Read(NamedTuple):
    receiver: str
    field: str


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
    writes: dict[str, list[ast.expr]]
    mutated: set[str]


class _BlockWrites(NamedTuple):
    states: list[_StateWrite]
    payloads: list[_PayloadWrite]


@final
class NoStateDependentNullable(ProjectRule):
    id = "no-state-dependent-nullable"
    code = "SARJ796"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Give a field that exists only in some states its own state type.",
        rationale="Code that branches on a status enum or phase attribute and then raises, checks `is not None` alongside the phase, or resets a sibling field on phase transition shows that the field only exists in specific states. Keeping it nullable on one flat object hides that invariant from the type checker, so every reader repeats the check or forgets it.",
        remediation="Model one type per state and put the field, non-nullable, only on the states that have it: frozen dataclasses joined by a union for in-process state, Pydantic models joined by `Field(discriminator=...)` for validated rows, built once where the row is read. A write input that must be in one state gets its own input type.",
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "The guard compares `receiver.state` with `is`, `is not`, `==`, `!=`, `in` or `not in` against members of one first-party enum with a direct standard enum base, resolved through imports, or against members of a `Literal[...]` state attribute on `self`. The receiver is a name or an attribute chain on a name, compared by its spelling, and must not be rebound inside the guarded block.",
            "Six shapes are reported: four raising/asserting guards on any receiver (`or`-chain with negative state and `is None`, `and`-chain with positive state and `is None`, nested `if field is None: raise` or `assert field is not None` inside a positive `if`/`match` on state), plus two stateful-class shapes on `self` when `self.<state>` is mutated across methods: a positive conjunction combining `self.<state>` with `self.<payload> is not None`, and a phase transition that resets `self.<payload>` to `None` (or `''`) for one state while another transition populates it for a different state.",
            "A None check on a non-`self` receiver that returns, continues or falls back to a default is not reported, because a filter cannot be told apart from a broken invariant. Immutable config attributes on `self` that are never mutated after `__init__`, Pydantic validator methods, tests and generated files are skipped.",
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
                for finding in _checks(function.body, contracts):
                    found.setdefault(finding.node, finding)
        for cls in context.nodes(ast.ClassDef):
            for finding in _class_checks(cls, contracts, context):
                found.setdefault(finding.node, finding)
        return [
            Diagnostic(
                context.path,
                finding.node.lineno,
                finding.node.col_offset + 1,
                self.code,
                finding.message,
                severity=Severity.WARNING,
            )
            for finding in sorted(found.values(), key=lambda item: (item.node.lineno, item.node.col_offset))
            if not context.suppressions.is_suppressed(finding.node.lineno, self.code)
        ]


def _is_pydantic_validator(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    return any(context.imports.resolved_symbol(_callee(item), sources=_PYDANTIC) for item in function.decorator_list)


def _required_message(receiver: str, field: str, state: str, members: str) -> str:
    return (
        f"`{receiver}.{field}` is required when `{receiver}.{state}` is "
        f"{members}, but its type allows None. Give each state its own type with `{field}` "
        "required where it exists: frozen dataclasses for in-process state, Pydantic variants with "
        "`Field(discriminator=...)` for rows, or a dedicated input type for a write."
    )


def _callee(decorator: ast.expr) -> ast.expr:
    match decorator:
        case ast.Call(func=func):
            return func
        case _:
            return decorator


def _checks(body: list[ast.stmt], contracts: DeclaredContracts) -> Iterator[_Finding]:
    for statement in _statements(body):
        match statement:
            case ast.If(test=test, body=inner):
                yield from _chain(statement, contracts)
                for term in _terms(test, ast.And):
                    if (state := _state_test(term, contracts, positive=True)) and not _rebinds(inner, state.receiver):
                        yield from _presence(inner, state)
            case ast.Match(subject=ast.Attribute(value=receiver, attr=field), cases=cases) if _receiver(receiver):
                yield from _match_checks(ast.unparse(receiver), field, cases, contracts)
            case _:
                pass


def _match_checks(
    receiver: str, field: str, cases: list[ast.match_case], contracts: DeclaredContracts
) -> Iterator[_Finding]:
    for case in cases:
        members = _enum_patterns(case.pattern, contracts)
        if members and not _rebinds(case.body, receiver):
            yield from _presence(case.body, _State(receiver, field, members))


def _chain(statement: ast.If, contracts: DeclaredContracts) -> Iterator[_Finding]:
    if not _raises(statement.body):
        return
    for operator, positive in ((ast.Or, False), (ast.And, True)):
        terms = _terms(statement.test, operator)
        states = [state for term in terms if (state := _state_test(term, contracts, positive=positive))]
        for state in states if len(terms) > 1 else ():
            yield from _sibling_checks(terms, state, is_none=True)


def _presence(body: list[ast.stmt], state: _State) -> Iterator[_Finding]:
    for statement in _statements(body):
        match statement:
            case ast.If(test=test, body=inner) if _raises(inner):
                yield from _sibling_checks(_terms(test, ast.Or), state, is_none=True)
            case ast.Assert(test=test):
                yield from _sibling_checks(_terms(test, ast.And), state, is_none=False)
            case _:
                pass


def _sibling_checks(tests: list[ast.expr], state: _State, *, is_none: bool) -> Iterator[_Finding]:
    for test in tests:
        read = _none_test(test, is_none=is_none)
        if read is not None and read.receiver == state.receiver and read.field != state.field:
            yield _Finding(test, _required_message(state.receiver, read.field, state.field, state.members))


def _statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    for statement in body:
        if isinstance(statement, _SCOPES):
            continue
        yield statement
        yield from _statements(_children(statement))


def _children(statement: ast.stmt) -> list[ast.stmt]:
    match statement:
        case (
            ast.If(body=body, orelse=orelse)
            | ast.For(body=body, orelse=orelse)
            | ast.AsyncFor(body=body, orelse=orelse)
            | ast.While(body=body, orelse=orelse)
        ):
            return body + orelse
        case ast.With(body=body) | ast.AsyncWith(body=body):
            return body
        case (
            ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=final)
            | ast.TryStar(body=body, handlers=handlers, orelse=orelse, finalbody=final)
        ):
            return body + [item for handler in handlers for item in handler.body] + orelse + final
        case ast.Match(cases=cases):
            return [item for case in cases for item in case.body]
        case _:
            return []


def _terms(test: ast.expr, operator: type[ast.boolop]) -> list[ast.expr]:
    match test:
        case ast.BoolOp(op=op, values=values) if isinstance(op, operator):
            return list(values)
        case _:
            return [test]


def _raises(body: list[ast.stmt]) -> bool:
    return bool(body) and isinstance(body[-1], ast.Raise)


def _receiver(node: ast.expr) -> bool:
    while isinstance(node, ast.Attribute):
        node = node.value
    return isinstance(node, ast.Name)


def _rebinds(body: list[ast.stmt], receiver: str) -> bool:
    root = receiver.split(".", 1)[0]
    return any(
        isinstance(node, ast.Name) and node.id == root and isinstance(node.ctx, ast.Store)
        for statement in body
        for node in ast.walk(statement)
    )


def _state_test(node: ast.expr, contracts: DeclaredContracts, *, positive: bool) -> _State | None:
    match node:
        case ast.Compare(left=ast.Attribute(value=receiver, attr=field), ops=[operator], comparators=[right]) if (
            _receiver(receiver)
        ):
            pass
        case _:
            return None
    match operator, right:
        case (ast.In(), ast.Set(elts=members) | ast.Tuple(elts=members)) if positive and members:
            pass
        case (ast.NotIn(), ast.Set(elts=members) | ast.Tuple(elts=members)) if not positive and members:
            pass
        case (ast.Is() | ast.Eq(), _) if positive:
            members = [right]
        case (ast.IsNot() | ast.NotEq(), _) if not positive:
            members = [right]
        case _:
            return None
    if not all(_enum_member(member, contracts) for member in members):
        return None
    return _State(ast.unparse(receiver), field, _spelled(members))


def _none_test(node: ast.expr, *, is_none: bool) -> _Read | None:
    match node:
        case ast.Compare(left=left, ops=[ast.Is() | ast.IsNot() as operator], comparators=[ast.Constant(value=None)]):
            pass
        case _:
            return None
    if isinstance(operator, ast.Is) is not is_none:
        return None
    match left:
        case (
            ast.NamedExpr(value=ast.Attribute(value=receiver, attr=field)) | ast.Attribute(value=receiver, attr=field)
        ) if _receiver(receiver):
            return _Read(ast.unparse(receiver), field)
        case _:
            return None


def _enum_patterns(pattern: ast.pattern, contracts: DeclaredContracts) -> str | None:
    match pattern:
        case ast.MatchOr(patterns=patterns):
            pass
        case _:
            patterns = [pattern]
    values = [item.value for item in patterns if isinstance(item, ast.MatchValue)]
    if len(values) != len(patterns) or not all(_enum_member(value, contracts) for value in values):
        return None
    return _spelled(values)


def _spelled(members: list[ast.expr]) -> str:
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
        yield from _self_conjunction_checks(method.body, state_domains, nullable_fields, contracts)
    yield from _phase_transition_resets(methods, state_domains, nullable_fields, contracts)


def _state_domains(
    cls: ast.ClassDef,
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef],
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
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef], annotations: dict[str, ast.expr]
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
    return _SelfWrites(writes, mutated)


def _infer_state_domain(
    annotation: ast.expr | None,
    values: list[ast.expr],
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
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef],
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
    state_attrs: set[str],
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
    for statement in _statements(method.body):
        yield from _self_assignments(statement)


def _self_conjunction_checks(
    body: list[ast.stmt],
    state_domains: dict[str, _StateDomain],
    nullable_fields: dict[str, str],
    contracts: DeclaredContracts,
) -> Iterator[_Finding]:
    for expr in _expressions(body):
        match expr:
            case ast.BoolOp(op=ast.And(), values=terms):
                yield from _conjunction_findings(terms, state_domains, nullable_fields, contracts)
            case _:
                pass


def _conjunction_findings(
    terms: list[ast.expr],
    state_domains: dict[str, _StateDomain],
    nullable_fields: dict[str, str],
    contracts: DeclaredContracts,
) -> Iterator[_Finding]:
    states = [state for term in terms if (state := _self_state_test(term, state_domains, contracts))]
    for state in states:
        yield from _conjunction_payload_hits(terms, state, nullable_fields)


def _conjunction_payload_hits(
    terms: list[ast.expr], state: _State, nullable_fields: dict[str, str]
) -> Iterator[_Finding]:
    for term in terms:
        read = _none_test(term, is_none=False)
        if read is not None and read.receiver == "self" and read.field != state.field and read.field in nullable_fields:
            yield _Finding(term, _required_message("self", read.field, state.field, state.members))


def _phase_transition_resets(
    methods: list[ast.FunctionDef | ast.AsyncFunctionDef],
    state_domains: dict[str, _StateDomain],
    nullable_fields: dict[str, str],
    contracts: DeclaredContracts,
) -> Iterator[_Finding]:
    resets: dict[_StatePayloadKey, list[_TransitionWrite]] = {}
    populates: dict[_StatePayloadKey, list[_TransitionWrite]] = {}
    for method in methods:
        is_init = method.name == "__init__"
        for block in _statement_blocks(method.body):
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
    key: _StatePayloadKey, reset_list: list[_TransitionWrite], pop_list: list[_TransitionWrite]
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
    block: list[ast.stmt],
    *,
    is_init: bool,
    state_domains: dict[str, _StateDomain],
    nullable_fields: dict[str, str],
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
    block: list[ast.stmt],
    state_domains: dict[str, _StateDomain],
    nullable_fields: dict[str, str],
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
    return _BlockWrites(state_writes, payload_writes)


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
    node: ast.expr, state_domains: dict[str, _StateDomain], contracts: DeclaredContracts
) -> _State | None:
    match node:
        case ast.Compare(
            left=ast.Attribute(value=ast.Name(id="self"), attr=field), ops=[operator], comparators=[right]
        ) if field in state_domains:
            pass
        case _:
            return None
    domain = state_domains[field]
    match operator, right:
        case (ast.In(), ast.Set(elts=members) | ast.Tuple(elts=members)) if members:
            pass
        case (ast.Is() | ast.Eq(), _):
            members = [right]
        case _:
            return None
    resolved = [_state_member_value(member, domain, contracts) for member in members]
    if not all(item is not None for item in resolved):
        return None
    return _State("self", field, _spelled(members))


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


def _expressions(body: list[ast.stmt]) -> Iterator[ast.expr]:
    stack: list[ast.AST] = list(body)
    while stack:
        node = stack.pop()
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.Lambda() | ast.ClassDef():
                continue
            case ast.expr():
                yield node
            case _:
                pass
        stack.extend(ast.iter_child_nodes(node))


def _statement_blocks(body: list[ast.stmt]) -> Iterator[list[ast.stmt]]:
    yield body
    for statement in body:
        if isinstance(statement, _SCOPES):
            continue
        match statement:
            case (
                ast.If(body=inner, orelse=orelse)
                | ast.For(body=inner, orelse=orelse)
                | ast.AsyncFor(body=inner, orelse=orelse)
                | ast.While(body=inner, orelse=orelse)
            ):
                yield from _statement_blocks(inner)
                if orelse:
                    yield from _statement_blocks(orelse)
            case ast.With(body=inner) | ast.AsyncWith(body=inner):
                yield from _statement_blocks(inner)
            case (
                ast.Try(body=inner, handlers=handlers, orelse=orelse, finalbody=final)
                | ast.TryStar(body=inner, handlers=handlers, orelse=orelse, finalbody=final)
            ):
                yield from _statement_blocks(inner)
                for handler in handlers:
                    yield from _statement_blocks(handler.body)
                if orelse:
                    yield from _statement_blocks(orelse)
                if final:
                    yield from _statement_blocks(final)
            case ast.Match(cases=cases):
                for case in cases:
                    yield from _statement_blocks(case.body)
            case _:
                pass
