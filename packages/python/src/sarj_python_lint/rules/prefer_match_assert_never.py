from __future__ import annotations

import ast
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from itertools import chain
import re
from typing import TYPE_CHECKING, NamedTuple, final, override

from sarj_python_lint._file_context import PythonFileContext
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
from sarj_python_lint.rules._ast_index import children as child_nodes, walk as walk_ast
from sarj_python_lint.rules._declared_contracts import DeclaredAnnotation, DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._docstrings import without_docstring
from sarj_python_lint.rules._enum_declarations import class_enum_members, closed_enum_class, stdlib_enum_base
from sarj_python_lint.rules._finite_literal_dispatch import rejecting_body
from sarj_python_lint.rules._project_index import SymbolRef
from sarj_python_lint.rules._suite_flow import previous_statements
from sarj_python_lint.rules._suppression_comments import scan_comments_or_none


if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

    from sarj_python_lint.rules._imports import ImportIndex
    from sarj_python_lint.rules._project_index import SourceUnit


_MIN_ARMS = 2
_MAX_ALIAS_DEPTH = 8
_MAX_LISTED_MEMBERS = 4

_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum", "ReprEnum"})
_ARGUMENT_IGNORE = re.compile(r"^(?:type|pyright):\s*ignore\b(?:\[([^\]]*)\])?")
_TYPING_SOURCES = frozenset({"typing", "typing_extensions"})
_DATACLASS_SOURCES = frozenset({"dataclasses"})
_MIN_SINGLE_ARM_ENUM_MEMBERS = 3


class _EnumDomain(NamedTuple):
    declaration: ast.ClassDef
    members: frozenset[str]


class _EnumCoverage(NamedTuple):
    domain: _EnumDomain
    covered: frozenset[str]


class _EnumComparison(NamedTuple):
    target: ast.expr
    coverage: _EnumCoverage


@dataclass(frozen=True, slots=True)
class _EnumChain:
    target: ast.expr
    coverage: _EnumCoverage
    branches: tuple[ast.If, ...]


class _ClassArm(NamedTuple):
    pattern: ast.MatchClass
    case: ast.match_case


class _ClassArmEnum(NamedTuple):
    attribute: str
    coverage: _EnumCoverage
    returns_bool: bool


class _Binding(NamedTuple):
    name: str
    line: int


type _EnumLookup = Callable[[ast.expr], _EnumDomain | None]


@final
class PreferMatchAssertNever(ProjectRule):
    id: str = "prefer-match-assert-never"
    code: str = "SARJ032"
    documentation = RuleDocumentation(
        summary="Typed enum and class-union dispatch must not silently ignore unhandled members.",
        rationale=(
            "A wildcard or else branch can hide missing enum members or union variants and let newly added ones inherit "
            "default behavior. "
            "Suppressing the argument-type error at assert_never also disables its static exhaustiveness guarantee."
        ),
        remediation=(
            "Handle enum members and union variant classes explicitly and group those that share a default. "
            "For an exhausted type, bind the catch-all value and pass it to `typing.assert_never`; "
            "raise an explicit exception when static exhaustiveness is unavailable. Narrow the accepted type or "
            "handle missing variants instead of suppressing assert_never's argument check."
        ),
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Argument-type ignores on assert_never require manual review, including when local branches already handle every enum member. Their comments can affect type checking and carry context reviewers need.",
            "The no-op error handles parameters annotated with a local enum or a resolved imported closed enum. The defaulting check handles match and if/elif dispatch on names and attribute chains, with or without a `None` arm, including enums resolved through direct first-party imports or one re-export, and warns on single-arm `if x is Enum.A: ... else: ...` splits over 3+ member enums when the subject is strictly typed as that enum.",
            "In a non-generic module-level function, adjacent guards after an optional docstring must each compare the same enum parameter to a distinct member with `==` or `is` and return a value. The function must contain at least two such guards and end with a return of a constant or a name other than the parameter. Literal boolean predicates are skipped.",
            "The defaulting check requires a direct standard enum base and distinct literal string or integer members. It skips guarded arms, generated files, and dynamic or unresolved enum domains.",
            "The defaulting check skips a local whose only bindings are assignments of a proper enum subset in the immediately preceding match.",
            "The class-union defaulting check requires an unguarded match whose arms are only class patterns or `case None`, ending in a catch-all, on a parameter, single-binding annotated or attribute-initialized local, or attribute chain rooted in `self` or an annotated parameter. The declared annotation must resolve through unions, Optional, Annotated, and single-binding module aliases, including first-party imported ones, to first-party class or dataclass declarations only.",
            "The class-union defaulting check skips unresolved, third-party, builtin, or parameterised union members, pattern classes outside the union, dispatch naming fewer than two members, variants whose base class has an arm, dispatch nested in a match on the same subject, and variants named by an earlier isinstance check on the subject in the same function.",
            "For a stable parameter, an earlier match in the same function body can rule out variants covered by an unguarded bare class pattern in a leading arm that returns or raises. An earlier arm that can fall through to the later match ends this proof.",
            "The class-pattern check warns when unguarded arms such as `Failure(error=Refusal.TAKEN)` name some members of a resolved closed enum and a later unguarded `Failure()` arm answers for the rest. It skips an arm that raises, reads the matched value, completes a boolean predicate, or follows an arm that already matches every instance, and arms with positional patterns or more than one attribute. Members named by any earlier arm count as named, and a field declared as a `Literal` of enum members can hold only those; members listed through a type parameter are not read.",
            "Independently warns on import-proven assert_never calls with a trailing blanket or argument-type ignore; module-wide disables are not analyzed.",
        ),
        examples={
            "exhaustiveness-suppression": RuleExample(
                title="An already exhaustive dispatch still reports its argument-type ignore",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/dispatch.py": "from enum import StrEnum\nfrom typing import assert_never\n"
                    "class Status(StrEnum):\n    READY = 'ready'\n    DONE = 'done'\n"
                    "def label(status: Status) -> str:\n"
                    "    if status is Status.READY:\n        return 'Ready'\n"
                    "    if status is Status.DONE:\n        return 'Done'\n"
                    "    assert_never(status)  # type: ignore[arg-type]\n"
                },
                focus_path="app/dispatch.py",
                expected_count=1,
            ),
            "silent-closed-set-wildcard": RuleExample(
                title="Closed-set match silently ignores a variant",
                outcome=ExampleOutcome.MATCH,
                files={
                    "dispatch.py": 'from enum import StrEnum\n\nclass Kind(StrEnum):\n    A = "a"\n    B = "b"\n    C = "c"\n\ndef handle(kind: Kind) -> None:\n    match kind:\n        case Kind.A:\n            handle_a()\n        case Kind.B:\n            handle_b()\n        case _:\n            pass\n'
                },
                focus_path="dispatch.py",
                expected_count=1,
                public=True,
            ),
            "defaulting-enum-wildcard": RuleExample(
                scenario="explicit-enum-default",
                title="An enum wildcard hides the members that share a default",
                outcome=ExampleOutcome.MATCH,
                files={
                    "dispatch.py": 'from enum import StrEnum\n\nclass Job(StrEnum):\n    CALLER_EXPERIENCE = "caller_experience"\n    JUDGE = "judge"\n    TRANSCRIPT = "transcript"\n    REPORT = "report"\n\ndef max_output_tokens(job: Job) -> int:\n    match job:\n        case Job.CALLER_EXPERIENCE:\n            return 4_000\n        case Job.JUDGE:\n            return 8_000\n        case _:\n            return 2_000\n'
                },
                focus_path="dispatch.py",
                expected_count=1,
                public=True,
            ),
            "explicit-enum-default": RuleExample(
                scenario="explicit-enum-default",
                title="Group enum members that share a default",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "dispatch.py": 'from enum import StrEnum\nfrom typing import assert_never\n\nclass Job(StrEnum):\n    CALLER_EXPERIENCE = "caller_experience"\n    JUDGE = "judge"\n    TRANSCRIPT = "transcript"\n    REPORT = "report"\n\ndef max_output_tokens(job: Job) -> int:\n    match job:\n        case Job.CALLER_EXPERIENCE:\n            return 4_000\n        case Job.JUDGE:\n            return 8_000\n        case Job.TRANSCRIPT | Job.REPORT:\n            return 2_000\n        case _ as unreachable:\n            assert_never(unreachable)\n'
                },
                focus_path="dispatch.py",
                expected_count=0,
                public=True,
            ),
            "defaulting-union-wildcard": RuleExample(
                scenario="explicit-union-default",
                title="A class-union wildcard classifies every unnamed variant",
                outcome=ExampleOutcome.MATCH,
                files={
                    "suite_result.py": 'from typing import Annotated, Literal\n\nfrom pydantic import BaseModel, Field\n\nclass LegacyFailure(BaseModel, frozen=True):\n    kind: Literal["legacy"] = "legacy"\n    phase: str\n\nclass DispatchFailure(BaseModel, frozen=True):\n    kind: Literal["dispatch"] = "dispatch"\n\nclass TimeoutFailure(BaseModel, frozen=True):\n    kind: Literal["timeout"] = "timeout"\n\nclass VerificationFailure(BaseModel, frozen=True):\n    kind: Literal["verification"] = "verification"\n\ntype FailureCause = Annotated[\n    LegacyFailure | DispatchFailure | TimeoutFailure | VerificationFailure, Field(discriminator="kind")\n]\n\nclass SuiteFailure(BaseModel, frozen=True):\n    cause: FailureCause\n\n    @property\n    def failure_phase(self) -> str:\n        match self.cause:\n            case LegacyFailure(phase=phase):\n                return phase\n            case DispatchFailure():\n                return "dispatch"\n            case TimeoutFailure():\n                return "timeout"\n            case _:\n                return "verification"\n'
                },
                focus_path="suite_result.py",
                expected_count=1,
                public=True,
            ),
            "explicit-union-default": RuleExample(
                scenario="explicit-union-default",
                title="Name every union variant and reject the rest",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "suite_result.py": 'from typing import Annotated, Literal, assert_never\n\nfrom pydantic import BaseModel, Field\n\nclass LegacyFailure(BaseModel, frozen=True):\n    kind: Literal["legacy"] = "legacy"\n    phase: str\n\nclass DispatchFailure(BaseModel, frozen=True):\n    kind: Literal["dispatch"] = "dispatch"\n\nclass TimeoutFailure(BaseModel, frozen=True):\n    kind: Literal["timeout"] = "timeout"\n\nclass VerificationFailure(BaseModel, frozen=True):\n    kind: Literal["verification"] = "verification"\n\ntype FailureCause = Annotated[\n    LegacyFailure | DispatchFailure | TimeoutFailure | VerificationFailure, Field(discriminator="kind")\n]\n\nclass SuiteFailure(BaseModel, frozen=True):\n    cause: FailureCause\n\n    @property\n    def failure_phase(self) -> str:\n        match self.cause:\n            case LegacyFailure(phase=phase):\n                return phase\n            case DispatchFailure():\n                return "dispatch"\n            case TimeoutFailure():\n                return "timeout"\n            case VerificationFailure():\n                return "verification"\n            case _ as unreachable:\n                assert_never(unreachable)\n'
                },
                focus_path="suite_result.py",
                expected_count=0,
                public=True,
            ),
            "class-arm-default": RuleExample(
                title="A bare class arm answers for refusals it does not name",
                outcome=ExampleOutcome.MATCH,
                files={
                    "answer.py": 'from dataclasses import dataclass\nfrom enum import StrEnum\n\nclass Refusal(StrEnum):\n    TAKEN = "taken"\n    CHANGED = "changed"\n    MISSING = "missing"\n\n@dataclass(frozen=True)\nclass Failure:\n    error: Refusal\n\ndef status(outcome: Failure) -> int:\n    match outcome:\n        case Failure(error=Refusal.TAKEN):\n            return 409\n        case Failure():\n            return 404\n'
                },
                focus_path="answer.py",
                expected_count=1,
            ),
            "explicit-closed-set-failure": RuleExample(
                title="Closed-set match rejects an unhandled variant",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "dispatch.py": 'from enum import StrEnum\nfrom typing import assert_never\n\nclass Kind(StrEnum):\n    A = "a"\n    B = "b"\n    C = "c"\n\ndef handle(kind: Kind) -> None:\n    match kind:\n        case Kind.A:\n            handle_a()\n        case Kind.B:\n            handle_b()\n        case Kind.C:\n            handle_c()\n        case _ as unreachable:\n            assert_never(unreachable)\n'
                },
                focus_path="dispatch.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated:
            return []
        tree = context.tree
        if tree is None:
            return []
        local_domains = _legacy_enum_domains(context, tree)
        local_enums = frozenset(local_domains)

        def local_enum(expression: ast.expr) -> _EnumDomain | None:
            return local_domains.get(expression.id) if isinstance(expression, ast.Name) else None

        @cache
        def contracts() -> DeclaredContracts:
            return DeclaredContracts(context)

        def closed_enum(expression: ast.expr) -> _EnumDomain | None:
            found = closed_enum_class(expression, contracts())
            return _EnumDomain(found.declared.declaration, found.members) if found is not None else None

        diags = _suppressed_exhaustiveness_calls(context, self.code)
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if (finding := _return_guard_error(function, context, closed_enum, self.code)) is not None:
                diags.append(finding)
        consumed_elifs: set[int] = set()
        for node in context.nodes(ast.Match, ast.If):
            if id(node) in consumed_elifs:
                continue
            finding = (
                _silent_dispatch_error(
                    node,
                    context,
                    local_enums,
                    local_enum,
                    closed_lookup=closed_enum,
                    contracts=contracts,
                    consumed_elifs=consumed_elifs,
                    code=self.code,
                )
                or _defaulting_error(node, context, closed_enum, self.code)
                or _single_arm_enum_if_warning(node, context, closed_enum, contracts, self.code)
                or _union_defaulting_error(node, context, contracts, self.code)
            )
            if finding is not None:
                diags.append(finding)
            if isinstance(node, ast.Match):
                diags.extend(_class_arm_default_warnings(node, context, closed_enum, contracts, self.code))
        diags.sort(key=lambda d: (d.line, d.col))
        return diags


def _silent_dispatch_error(
    node: ast.Match | ast.If,
    context: PythonFileContext,
    local_enums: frozenset[str],
    lookup: _EnumLookup,
    *,
    closed_lookup: _EnumLookup,
    contracts: Callable[[], DeclaredContracts],
    consumed_elifs: set[int],
    code: str,
) -> Diagnostic | None:
    if isinstance(node, ast.Match):
        enum_name = _annotated_local_enum(context, node.subject, node, local_enums) if local_enums else None
        wildcard = _silent_enum_wildcard(node, enum_name, lookup)
        if wildcard is None:
            resolved = _silent_closed_enum_wildcard(node, context, closed_lookup, contracts)
            if resolved is None:
                return None
            enum_name, wildcard = resolved
        anchor = wildcard.pattern
        message = (
            f"typed `{enum_name}` match has a no-op catch-all — an unhandled member "
            "is silently ignored; bind it and call `assert_never`, or raise."
        )
    else:
        enum_name = (
            _silent_enum_chain(context, node, local_enums, lookup, consumed_elifs) if local_enums else None
        ) or _silent_closed_enum_chain(context, node, closed_lookup, contracts, consumed_elifs)
        if enum_name is None:
            return None
        anchor = node
        message = (
            f"typed `{enum_name}` if/elif dispatch has a no-op `else` — an unhandled "
            "member is silently ignored; prefer match/case with `assert_never`, or raise."
        )
    return Diagnostic(
        path=context.path,
        line=anchor.lineno,
        col=anchor.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=message,
    )


def _suppressed_exhaustiveness_calls(context: PythonFileContext, code: str) -> list[Diagnostic]:
    if "ignore" not in context.source:
        return []
    comments = scan_comments_or_none(context.source)
    if comments is None:
        return []
    ignored_lines = {
        comment.line for comment in comments if not comment.standalone and _ignores_argument_type(comment.body)
    }
    findings: list[Diagnostic] = []
    for call in context.nodes(ast.Call):
        if not context.imports.resolves(call.func, sources=_TYPING_SOURCES, symbol="assert_never"):
            continue
        call_lines = range(call.lineno, (call.end_lineno or call.lineno) + 1)
        if not any(line in ignored_lines for line in call_lines):
            continue
        if any(context.suppressions.is_suppressed(line, code) for line in call_lines):
            continue
        findings.append(
            Diagnostic(
                path=context.path,
                line=call.lineno,
                col=call.col_offset + 1,
                code=code,
                severity=Severity.WARNING,
                message=(
                    "assert_never has its argument-type check suppressed; handle the missing variants, narrow "
                    "the accepted type, or use an explicit runtime exception instead of claiming exhaustiveness."
                ),
            )
        )
    return findings


def _ignores_argument_type(comment: str) -> bool:
    match = _ARGUMENT_IGNORE.match(comment)
    if match is None:
        return False
    codes = match.group(1)
    return codes is None or not {"reportArgumentType", "arg-type"}.isdisjoint(code.strip() for code in codes.split(","))


def _legacy_enum_domains(context: PythonFileContext, tree: ast.Module) -> dict[str, _EnumDomain]:
    return {
        node.name: _EnumDomain(node, class_enum_members(node))
        for node in tree.body
        if isinstance(node, ast.ClassDef)
        and any(_is_enum_base(base, context.imports) for base in node.bases)
        and sum(bound == node.name for bound, _ in _scope_bindings(tree.body)) == 1
    }


def _is_enum_base(base: ast.expr, imports: ImportIndex) -> bool:
    return stdlib_enum_base(base, imports) in _ENUM_BASES


def _annotated_local_enum(
    context: PythonFileContext,
    subject: ast.expr,
    anchor: ast.stmt,
    local_enums: frozenset[str],
) -> str | None:
    if not isinstance(subject, ast.Name):
        return None
    scopes = [
        scope
        for scope in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        if scope.lineno <= anchor.lineno <= (scope.end_lineno or scope.lineno)
    ]
    if not scopes:
        return None
    scope = min(scopes, key=lambda candidate: (candidate.end_lineno or candidate.lineno) - candidate.lineno)
    parameters = (
        *scope.args.posonlyargs,
        *scope.args.args,
        *scope.args.kwonlyargs,
        *((scope.args.vararg,) if scope.args.vararg is not None else ()),
        *((scope.args.kwarg,) if scope.args.kwarg is not None else ()),
    )
    parameter = next((arg for arg in parameters if arg.arg == subject.id), None)
    if parameter is None:
        return None
    enum_name = _simple_annotation_name(parameter.annotation)
    if enum_name not in local_enums:
        return None
    bindings = _scope_bindings(scope.body)
    if any(name == enum_name for name, _ in bindings) or any(argument.arg == enum_name for argument in parameters):
        return None
    if any(name == subject.id and line < anchor.lineno for name, line in bindings):
        return None
    return enum_name


def _scope_bindings(statements: Sequence[ast.stmt]) -> list[_Binding]:
    bindings: list[_Binding] = []

    def visit(node: ast.AST) -> None:
        match node:
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                bindings.append(_Binding(node.name, node.lineno))
                return
            case ast.Import() | ast.ImportFrom():
                bindings.extend(
                    _Binding(alias.asname or alias.name.partition(".")[0], node.lineno)
                    for alias in node.names
                    if alias.name != "*"
                )
                return
            case ast.Name(id=name, ctx=(ast.Store() | ast.Del())):
                bindings.append(_Binding(name, node.lineno))
            case _:
                pass
        for child in child_nodes(node):
            visit(child)

    for statement in statements:
        visit(statement)
    return bindings


def _simple_annotation_name(annotation: ast.expr | None) -> str | None:
    match annotation:
        case ast.Name(id=name) | ast.Constant(value=str(name)):
            return name
        case _:
            return None


def _silent_enum_wildcard(
    node: ast.Match,
    enum_name: str | None,
    lookup: _EnumLookup,
) -> ast.match_case | None:
    if enum_name is None or len(node.cases) < _MIN_ARMS + 1:
        return None
    last = node.cases[-1]
    if not _is_silent_body(last.body) or all(_is_assignment_only(case.body) for case in node.cases[:-1]):
        return None
    coverage = _match_coverage(node, lookup)
    if coverage is not None and coverage.domain.declaration.name == enum_name and len(coverage.covered) >= _MIN_ARMS:
        return last
    return None


def _silent_closed_enum_wildcard(
    node: ast.Match,
    context: PythonFileContext,
    lookup: _EnumLookup,
    contracts: Callable[[], DeclaredContracts],
) -> tuple[str, ast.match_case] | None:
    if len(node.cases) < _MIN_ARMS + 1:
        return None
    last = node.cases[-1]
    if not _is_silent_body(last.body) or all(_is_assignment_only(case.body) for case in node.cases[:-1]):
        return None
    coverage = _match_coverage(node, lookup)
    if coverage is None or len(coverage.covered) < _MIN_ARMS:
        return None
    if not _subject_is_exact_enum(node.subject, node, coverage.domain.declaration, context, contracts()):
        return None
    return coverage.domain.declaration.name, last


def _match_coverage(node: ast.Match, lookup: _EnumLookup) -> _EnumCoverage | None:
    if not _is_catch_all(node.cases[-1].pattern) or any(case.guard is not None for case in node.cases):
        return None
    return _enum_member_set(chain.from_iterable(_pattern_values(case.pattern) for case in node.cases[:-1]), lookup)


def _is_catch_all(pattern: ast.pattern) -> bool:
    match pattern:
        case ast.MatchAs(pattern=None) | ast.MatchAs(pattern=ast.MatchAs(pattern=None, name=None)):
            return True
        case _:
            return False


def _is_assignment_only(body: Sequence[ast.stmt]) -> bool:
    return all(isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)) for stmt in body)


def _is_silent_body(body: Sequence[ast.stmt]) -> bool:
    if len(body) != 1:
        return False
    statement = body[0]
    if isinstance(statement, (ast.Pass, ast.Continue)):
        return True
    if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
        return True
    return isinstance(statement, ast.Return) and (
        statement.value is None or (isinstance(statement.value, ast.Constant) and statement.value.value is None)
    )


def _pattern_values(pattern: ast.pattern) -> Iterator[ast.expr | None]:
    match pattern:
        case ast.MatchValue(value=value):
            yield value
        case ast.MatchOr(patterns=subpatterns):
            for subpattern in subpatterns:
                yield from _pattern_values(subpattern)
        case ast.MatchAs(pattern=ast.pattern() as inner):
            yield from _pattern_values(inner)
        case ast.MatchSingleton(value=None):
            pass
        case _:
            yield None


def _silent_enum_chain(
    context: PythonFileContext,
    head: ast.If,
    local_enums: frozenset[str],
    lookup: _EnumLookup,
    consumed_elifs: set[int],
) -> str | None:
    parsed = _enum_chain(head, lookup)
    if parsed is None:
        return None
    if len(parsed.coverage.covered) < _MIN_ARMS or not _is_silent_body(parsed.branches[-1].orelse):
        return None
    if all(_is_assignment_only(branch.body) for branch in parsed.branches):
        return None
    enum_name = parsed.coverage.domain.declaration.name
    if _annotated_local_enum(context, parsed.target, head, local_enums) != enum_name:
        return None
    consumed_elifs.update(id(branch) for branch in parsed.branches[1:])
    return enum_name


def _silent_closed_enum_chain(
    context: PythonFileContext,
    head: ast.If,
    lookup: _EnumLookup,
    contracts: Callable[[], DeclaredContracts],
    consumed_elifs: set[int],
) -> str | None:
    if (parsed := _enum_chain(head, lookup)) is None:
        return None
    if len(parsed.coverage.covered) < _MIN_ARMS or not _is_silent_body(parsed.branches[-1].orelse):
        return None
    if all(_is_assignment_only(branch.body) for branch in parsed.branches):
        return None
    if not _subject_is_exact_enum(parsed.target, head, parsed.coverage.domain.declaration, context, contracts()):
        return None
    consumed_elifs.update(id(branch) for branch in parsed.branches[1:])
    return parsed.coverage.domain.declaration.name


def _enum_chain(head: ast.If, lookup: _EnumLookup, *, elif_only: bool = False) -> _EnumChain | None:
    branches: list[ast.If] = []
    covered: set[str] = set()
    comparison_count = 0
    domain: _EnumDomain | None = None
    subject: ast.expr | None = None
    target = ""
    branch: ast.If | None = head
    while branch is not None:
        compared = _none_comparison_target(branch.test)
        if compared is None:
            parsed = _enum_comparison(branch.test, lookup)
            if parsed is None or (domain is not None and parsed.coverage.domain != domain):
                return None
            compared = parsed.target
            domain = parsed.coverage.domain
            covered.update(parsed.coverage.covered)
            comparison_count += 1
        if subject is None:
            subject, target = compared, ast.dump(compared)
        elif ast.dump(compared) != target:
            return None
        branches.append(branch)
        match branch.orelse:
            case [ast.If() as child] if not elif_only or child.col_offset == head.col_offset:
                branch = child
            case _:
                branch = None
    if subject is None or domain is None or max(len(covered), comparison_count) < min(_MIN_ARMS, len(branches)):
        return None
    return _EnumChain(subject, _EnumCoverage(domain, frozenset(covered)), tuple(branches))


def _none_comparison_target(test: ast.expr) -> ast.expr | None:
    match test:
        case (
            ast.Compare(left=target, ops=[ast.Is() | ast.Eq()], comparators=[ast.Constant(value=None)])
            | ast.Compare(left=ast.Constant(value=None), ops=[ast.Is() | ast.Eq()], comparators=[target])
        ):
            return target
        case _:
            return None


def _defaulting_error(
    node: ast.Match | ast.If, context: PythonFileContext, lookup: _EnumLookup, code: str
) -> Diagnostic | None:
    if isinstance(node, ast.Match):
        last = node.cases[-1]
        subject = node.subject
        body, anchor = last.body, last.pattern
        coverage = _match_coverage(node, lookup)
    else:
        if not _starts_elif_chain(node, context):
            return None
        parsed = _enum_chain(node, lookup, elif_only=True)
        if parsed is None:
            return None
        subject, coverage = parsed.target, parsed.coverage
        body, anchor = parsed.branches[-1].orelse, node
    if coverage is None or not body or _attribute_chain(subject) is None:
        return None
    missing = coverage.domain.members - coverage.covered
    if not missing or (
        isinstance(subject, ast.Name)
        and context.parents.get(coverage.domain.declaration) is context.tree
        and _is_silent_body(body)
    ):
        return None
    if rejecting_body(body, node, context) is not False or _assigns_enum_subset(
        node, subject, coverage, context, lookup
    ):
        return None
    return _enum_default_diagnostic(anchor, context, coverage.domain.declaration.name, missing, code)


def _return_guard_error(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    lookup: _EnumLookup,
    code: str,
) -> Diagnostic | None:
    if function.type_params or context.parents.get(function) is not context.tree:
        return None
    body = without_docstring(function.body)
    if (
        len(body) <= _MIN_ARMS
        or not isinstance(fallback := body[-1], ast.Return)
        or not isinstance(fallback.value, ast.Constant | ast.Name)
    ):
        return None
    parsed = _return_guards(body[:-1], lookup)
    if parsed is None or not isinstance(parsed.target, ast.Name):
        return None
    subject, domain = parsed.target, parsed.coverage.domain
    if isinstance(fallback.value, ast.Name) and fallback.value.id == subject.id:
        return None
    missing = domain.members - parsed.coverage.covered
    if not missing or (_is_bool_return_body([fallback]) and all(_is_bool_return_body(b.body) for b in parsed.branches)):
        return None
    args = function.args
    parameters = (*args.posonlyargs, *args.args, *args.kwonlyargs)
    annotation = next((parameter.annotation for parameter in parameters if parameter.arg == subject.id), None)
    resolved = context.annotation_semantics.resolve_alias(annotation)
    if resolved is None or lookup(resolved) != domain:
        return None
    return _enum_default_diagnostic(fallback, context, domain.declaration.name, missing, code)


def _return_guards(guards: Sequence[ast.stmt], lookup: _EnumLookup) -> _EnumChain | None:
    branches: list[ast.If] = []
    covered: set[str] = set()
    subject: ast.Name | None = None
    domain: _EnumDomain | None = None
    for guard in guards:
        match guard:
            case ast.If(body=[ast.Return(value=ast.expr())], orelse=[]):
                parsed = _single_member_enum_comparison(guard.test, lookup)
            case _:
                return None
        if parsed is None or not isinstance(parsed.target, ast.Name):
            return None
        if subject is None:
            subject, domain = parsed.target, parsed.coverage.domain
        elif subject.id != parsed.target.id or domain != parsed.coverage.domain:
            return None
        branches.append(guard)
        covered.update(parsed.coverage.covered)
    if subject is None or domain is None or len(covered) != len(branches):
        return None
    return _EnumChain(subject, _EnumCoverage(domain, frozenset(covered)), tuple(branches))


def _enum_default_diagnostic(
    anchor: ast.stmt | ast.pattern, context: PythonFileContext, enum_name: str, missing: frozenset[str], code: str
) -> Diagnostic:
    members = ", ".join(f"`{enum_name}.{member}`" for member in sorted(missing))
    remedy = "Add an explicit arm for it." if len(missing) == 1 else "Group them in an explicit arm."
    return Diagnostic(
        path=context.path,
        line=anchor.lineno,
        col=anchor.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=f"Enum dispatch routes {members} through the catch-all. {remedy}",
    )


def _single_arm_enum_if_warning(
    node: ast.Match | ast.If,
    context: PythonFileContext,
    lookup: _EnumLookup,
    contracts: Callable[[], DeclaredContracts],
    code: str,
) -> Diagnostic | None:
    if not isinstance(node, ast.If) or not node.orelse or _part_of_elif_chain(node, context):
        return None
    if len(node.orelse) == 1 and isinstance(node.orelse[0], ast.If):
        return None
    if (parsed := _single_member_enum_comparison(node.test, lookup)) is None:
        return None
    domain = parsed.coverage.domain
    if len(domain.members) < _MIN_SINGLE_ARM_ENUM_MEMBERS:
        return None
    missing = domain.members - parsed.coverage.covered
    if len(missing) < _MIN_ARMS:
        return None
    if _is_bool_return_body(node.body) and _is_bool_return_body(node.orelse):
        return None
    if rejecting_body(node.orelse, node, context) is not False or _assigns_enum_subset(
        node, parsed.target, parsed.coverage, context, lookup
    ):
        return None
    if not _subject_is_exact_enum(parsed.target, node, domain.declaration, context, contracts()):
        return None
    enum_name = domain.declaration.name
    sorted_missing = sorted(missing)
    members = ", ".join(f"`{enum_name}.{member}`" for member in sorted_missing[:_MAX_LISTED_MEMBERS])
    if len(sorted_missing) > _MAX_LISTED_MEMBERS:
        members += f" and {len(sorted_missing) - _MAX_LISTED_MEMBERS} more"
    return Diagnostic(
        path=context.path,
        line=node.lineno,
        col=node.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            f"Single-arm `{enum_name}` branch routes {members} through `else`. "
            "Prefer `match` with explicit arms or group the remaining members."
        ),
    )


def _part_of_elif_chain(node: ast.If, context: PythonFileContext) -> bool:
    if _starts_elif_chain(node, context):
        return True
    parent = context.parents.get(node)
    return isinstance(parent, ast.If) and parent.orelse == [node] and parent.col_offset == node.col_offset


def _is_bool_return_body(body: Sequence[ast.stmt]) -> bool:
    return (
        len(body) == 1
        and isinstance(body[0], ast.Return)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, bool)
    )


def _single_member_enum_comparison(test: ast.expr, lookup: _EnumLookup) -> _EnumComparison | None:
    match test:
        case ast.Compare(left=left, ops=[ast.Eq() | ast.Is()], comparators=[right]):
            right_member = _enum_member_set((right,), lookup)
            left_member = _enum_member_set((left,), lookup)
            if right_member is not None and left_member is None:
                return _EnumComparison(left, right_member)
            if left_member is not None and right_member is None:
                return _EnumComparison(right, left_member)
        case _:
            pass
    return None


def _subject_is_exact_enum(
    subject: ast.expr,
    anchor: ast.stmt,
    declaration: ast.ClassDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
) -> bool:
    annotations = _subject_annotations(subject, context, contracts, anchor=anchor)
    if len(annotations) != 1:
        return False
    declared = annotations[0]
    raw_members = list(contracts.semantics_for(declared.unit).transparent_members(declared.expression))
    if len(raw_members) != 1:
        return False
    member = raw_members[0]
    if isinstance(member, ast.Constant) and member.value is None:
        return False
    resolved = _union_class_type(contracts, member, declared.unit)
    return resolved is not None and resolved.declaration is declaration


def _union_defaulting_error(
    node: ast.Match | ast.If, context: PythonFileContext, contracts: Callable[[], DeclaredContracts], code: str
) -> Diagnostic | None:
    if not isinstance(node, ast.Match):
        return None
    last = node.cases[-1]
    if not _is_catch_all(last.pattern) or any(case.guard is not None for case in node.cases):
        return None
    patterns = list(chain.from_iterable(_pattern_classes(case.pattern) for case in node.cases[:-1]))
    if len(patterns) < _MIN_ARMS or None in patterns:
        return None
    missing = _unnamed_union_members(node, patterns, context, contracts())
    if not missing or rejecting_body(last.body, node, context) is not False:
        return None
    members = ", ".join(f"`{name}`" for name in missing[:_MAX_LISTED_MEMBERS])
    if len(missing) > _MAX_LISTED_MEMBERS:
        members += f" and {len(missing) - _MAX_LISTED_MEMBERS} more"
    remedy = "Add an explicit arm for it." if len(missing) == 1 else "Group them in an explicit arm."
    return Diagnostic(
        path=context.path,
        line=last.pattern.lineno,
        col=last.pattern.col_offset + 1,
        code=code,
        severity=Severity.ERROR,
        message=f"Union dispatch routes {members} through the catch-all. {remedy}",
    )


def _class_arm_default_warnings(
    node: ast.Match,
    context: PythonFileContext,
    lookup: _EnumLookup,
    contracts: Callable[[], DeclaredContracts],
    code: str,
) -> Iterator[Diagnostic]:
    arms = [
        _ClassArm(pattern, case)
        for case in node.cases
        for pattern in _pattern_alternatives(case.pattern)
        if isinstance(pattern, ast.MatchClass)
    ]
    for index, (pattern, case) in enumerate(arms):
        if case.guard is not None or pattern.patterns or pattern.kwd_patterns:
            continue
        earlier = [arm for arm in arms[:index] if ast.dump(arm.pattern.cls) == ast.dump(pattern.cls)]
        named = _enum_named_by_arms(earlier, lookup)
        if named is None or not _answers_by_default(case, named, node, context):
            continue
        possible = _field_enum_members(pattern.cls, named, contracts())
        if unnamed := possible - named.coverage.covered:
            yield _class_arm_default_diagnostic(pattern, context, named, unnamed, code)


def _enum_named_by_arms(arms: Sequence[_ClassArm], lookup: _EnumLookup) -> _ClassArmEnum | None:
    unguarded = [arm for arm in arms if arm.case.guard is None]
    if any(_matches_every_instance(arm.pattern) for arm in unguarded):
        return None
    found = [named for pattern, case in unguarded if (named := _class_arm_enum(pattern, case.body, lookup)) is not None]
    if not found:
        return None
    attribute, (domain, _), _ = found[0]
    return _ClassArmEnum(
        attribute,
        _EnumCoverage(domain, frozenset(_members_named_by_arms(arms, attribute, domain, lookup))),
        returns_bool=all(arm.returns_bool for arm in found),
    )


def _members_named_by_arms(
    arms: Sequence[_ClassArm], attribute: str, domain: _EnumDomain, lookup: _EnumLookup
) -> Iterator[str]:
    for arm in arms:
        for name, pattern in zip(arm.pattern.kwd_attrs, arm.pattern.kwd_patterns, strict=True):
            if name != attribute:
                continue
            for value in _pattern_values(pattern):
                coverage = _enum_member_set((value,), lookup)
                if coverage is not None and coverage.domain == domain:
                    yield from coverage.covered


def _matches_every_instance(pattern: ast.MatchClass) -> bool:
    return not pattern.patterns and all(
        isinstance(value, ast.MatchAs) and value.pattern is None for value in pattern.kwd_patterns
    )


def _answers_by_default(
    case: ast.match_case, named: _ClassArmEnum, node: ast.Match, context: PythonFileContext
) -> bool:
    return (
        not (named.returns_bool and _is_bool_return_body(case.body))
        and not _reads_match_value(case, node.subject)
        and rejecting_body(case.body, node, context) is False
    )


def _field_enum_members(owner: ast.expr, named: _ClassArmEnum, contracts: DeclaredContracts) -> frozenset[str]:
    domain = named.coverage.domain
    if contracts.unit is None:
        return domain.members
    declared = _resolve_field_chain([DeclaredAnnotation(contracts.unit, owner)], [named.attribute], contracts)
    if len(declared) != 1 or (listed := _literal_enum_members(declared[0], domain, contracts)) is None:
        return domain.members
    return listed


def _literal_enum_members(
    declared: DeclaredAnnotation, domain: _EnumDomain, contracts: DeclaredContracts, depth: int = 0
) -> frozenset[str] | None:
    unit = declared.unit
    semantics = contracts.semantics_for(unit)
    members: set[str] = set()
    for member in semantics.transparent_members(declared.expression):
        match member, contracts.alias_value(member, unit):
            case ast.Constant(value=None), _:
                continue
            case ast.Subscript(value=wrapper, slice=item), None if semantics.imports.resolves(
                wrapper, sources=_TYPING_SOURCES, symbol="Literal"
            ):
                listed = _listed_enum_members(item, declared, domain, contracts)
            case _, DeclaredAnnotation() as alias if depth < _MAX_ALIAS_DEPTH:
                listed = _literal_enum_members(alias, domain, contracts, depth + 1)
            case _:
                return None
        if listed is None:
            return None
        members |= listed
    return frozenset(members) or None


def _listed_enum_members(
    item: ast.expr, declared: DeclaredAnnotation, domain: _EnumDomain, contracts: DeclaredContracts
) -> frozenset[str] | None:
    members: set[str] = set()
    for element in item.elts if isinstance(item, ast.Tuple) else (item,):
        match element:
            case ast.Constant(value=None):
                pass
            case ast.Attribute(value=owner, attr=name) if name in domain.members:
                found = contracts.class_type(owner, declared.unit)
                if found is None or found.declaration is not domain.declaration:
                    return None
                members.add(name)
            case _:
                return None
    return frozenset(members)


def _pattern_alternatives(pattern: ast.pattern) -> Iterator[ast.pattern]:
    match pattern:
        case ast.MatchAs(pattern=ast.pattern() as inner):
            yield from _pattern_alternatives(inner)
        case ast.MatchOr(patterns=subpatterns):
            for subpattern in subpatterns:
                yield from _pattern_alternatives(subpattern)
        case _:
            yield pattern


def _class_arm_enum(pattern: ast.MatchClass, body: Sequence[ast.stmt], lookup: _EnumLookup) -> _ClassArmEnum | None:
    match pattern:
        case ast.MatchClass(patterns=[], kwd_attrs=[attribute], kwd_patterns=[value]):
            coverage = _enum_member_set(_pattern_values(value), lookup)
            if coverage is None:
                return None
            return _ClassArmEnum(attribute, coverage, returns_bool=_is_bool_return_body(body))
        case _:
            return None


def _reads_match_value(case: ast.match_case, subject: ast.expr) -> bool:
    names = {
        found.name for found in walk_ast(case.pattern) if isinstance(found, ast.MatchAs) and found.name is not None
    }
    target = ast.dump(subject)
    return any(
        (isinstance(found, ast.Name) and found.id in names)
        or (isinstance(found, ast.expr) and ast.dump(found) == target)
        for statement in case.body
        for found in walk_ast(statement)
    )


def _class_arm_default_diagnostic(
    pattern: ast.MatchClass, context: PythonFileContext, arm: _ClassArmEnum, unnamed: frozenset[str], code: str
) -> Diagnostic:
    enum_name = arm.coverage.domain.declaration.name
    listed = sorted(unnamed)
    members = ", ".join(f"`{enum_name}.{member}`" for member in listed[:_MAX_LISTED_MEMBERS])
    if len(listed) > _MAX_LISTED_MEMBERS:
        members += f" and {len(listed) - _MAX_LISTED_MEMBERS} more"
    return Diagnostic(
        path=context.path,
        line=pattern.lineno,
        col=pattern.col_offset + 1,
        code=code,
        severity=Severity.WARNING,
        message=(
            f"`{ast.unparse(pattern.cls)}()` arm also covers {members}, which no arm names. "
            f"Bind `{arm.attribute}` and match its members."
        ),
    )


def _pattern_classes(pattern: ast.pattern, *, bare: bool = False) -> Iterator[ast.expr | None]:
    match pattern:
        case ast.MatchClass(cls=cls, patterns=positional, kwd_patterns=keywords) if not bare or not (
            positional or keywords
        ):
            yield cls
        case ast.MatchAs(pattern=ast.pattern() as inner):
            yield from _pattern_classes(inner, bare=bare)
        case ast.MatchOr(patterns=subpatterns):
            for subpattern in subpatterns:
                yield from _pattern_classes(subpattern, bare=bare)
        case ast.MatchSingleton(value=None):
            pass
        case _:
            yield None


def _unnamed_union_members(
    node: ast.Match, patterns: Sequence[ast.expr | None], context: PythonFileContext, contracts: DeclaredContracts
) -> list[str]:
    annotations = _subject_annotations(node.subject, context, contracts, anchor=node)
    if not annotations:
        return []
    members: set[SymbolRef | None] = set()
    for declared in annotations:
        members |= _union_classes(declared, contracts)
    named = {_class_symbol(pattern, contracts) for pattern in patterns if pattern is not None}
    if None in members or len(named) < _MIN_ARMS or not named <= members:
        return []
    missing = {
        member
        for member in members - named
        if member is not None and named.isdisjoint(contracts.project.ancestors(member))
    }
    if not missing or _narrowed_earlier(node, missing, context, contracts):
        return []
    exited = _earlier_match_exits(node, context, contracts)
    return sorted(
        member.name
        for member in missing - exited
        if not exited or exited.isdisjoint(contracts.project.ancestors(member))
    )


def _earlier_match_exits(node: ast.Match, context: PythonFileContext, contracts: DeclaredContracts) -> set[SymbolRef]:
    scope = context.parents.get(node)
    subject = node.subject
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef) or not isinstance(subject, ast.Name):
        return set()
    match context.runtime_bindings.lookup(scope, subject.id):
        case [ast.arg() as parameter] if context.parents.get(parameter) is scope.args:
            pass
        case _:
            return set()

    return {
        symbol
        for sibling in previous_statements(node, scope)
        if isinstance(sibling, ast.Match) and isinstance(sibling.subject, ast.Name) and sibling.subject.id == subject.id
        for pattern in _exiting_class_patterns(sibling)
        if (symbol := _class_symbol(pattern, contracts)) is not None
    }


def _exiting_class_patterns(node: ast.Match) -> Iterator[ast.expr]:
    for case in node.cases:
        if not isinstance(case.body[-1], ast.Return | ast.Raise):
            break
        if case.guard is None:
            for pattern in _pattern_classes(case.pattern, bare=True):
                if pattern is not None:
                    yield pattern


def _narrowed_earlier(
    node: ast.Match, missing: set[SymbolRef], context: PythonFileContext, contracts: DeclaredContracts
) -> bool:
    scope = context.static_resource_provenance.scope
    return any(
        earlier.lineno < node.lineno and scope(earlier) is scope(node) and _narrows(earlier, node, missing, contracts)
        for earlier in context.nodes(ast.Match, ast.Call)
    )


def _narrows(
    earlier: ast.Match | ast.Call, node: ast.Match, missing: set[SymbolRef], contracts: DeclaredContracts
) -> bool:
    subject = ast.dump(node.subject)
    match earlier:
        case ast.Match(subject=value, end_lineno=end):
            return end is not None and end >= node.lineno and ast.dump(value) == subject
        case ast.Call(func=ast.Name(id="isinstance"), args=[value, classes]) if ast.dump(value) == subject:
            references = (
                reference for reference in walk_ast(classes) if isinstance(reference, ast.Name | ast.Attribute)
            )
            return not missing.isdisjoint(_class_symbol(reference, contracts) for reference in references)
        case _:
            return False


def _subject_annotations(
    subject: ast.expr,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    *,
    anchor: ast.stmt | None,
    depth: int = 0,
) -> list[DeclaredAnnotation]:
    if depth >= _MAX_ALIAS_DEPTH or contracts.unit is None or (parts := _attribute_chain(subject)) is None:
        return []
    root, fields = parts
    scope = context.static_resource_provenance.scope(root)
    if not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return []
    bindings = context.runtime_bindings.lookup(scope, root.id)
    if not bindings or len(bindings) != 1:
        return []
    binding = bindings[0]
    if anchor is not None and isinstance(binding, ast.Name) and binding.lineno > anchor.lineno:
        return []
    base = _binding_annotations(binding, scope, context, contracts, anchor=anchor, depth=depth)
    if not base:
        return []
    return _resolve_field_chain(base, fields, contracts)


def _attribute_chain(expression: ast.expr) -> tuple[ast.Name, list[str]] | None:
    fields: list[str] = []
    current = expression
    while isinstance(current, ast.Attribute):
        fields.append(current.attr)
        current = current.value
    if not isinstance(current, ast.Name):
        return None
    fields.reverse()
    return current, fields


def _binding_annotations(
    binding: ast.AST,
    scope: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    contracts: DeclaredContracts,
    *,
    anchor: ast.stmt | None,
    depth: int,
) -> list[DeclaredAnnotation]:
    if contracts.unit is None:
        return []
    match binding:
        case ast.arg(annotation=annotation) as parameter:
            if annotation is not None:
                return [DeclaredAnnotation(contracts.unit, annotation)]
            if (owner := _receiver_class(parameter, scope, contracts)) is not None:
                return [DeclaredAnnotation(owner.unit, ast.Name(id=owner.declaration.name, ctx=ast.Load()))]
            return []
        case ast.Name():
            parent = context.parents.get(binding)
            if isinstance(parent, ast.AnnAssign) and parent.target is binding:
                return [DeclaredAnnotation(contracts.unit, parent.annotation)]
            if isinstance(parent, ast.Assign) and len(parent.targets) == 1 and parent.targets[0] is binding:
                value = _unwrap_none_conditional(parent.value)
                return _subject_annotations(value, context, contracts, anchor=anchor, depth=depth + 1)
            return []
        case _:
            return []


def _unwrap_none_conditional(value: ast.expr) -> ast.expr:
    match value:
        case ast.IfExp(body=body, orelse=ast.Constant(value=None)):
            return body
        case ast.IfExp(body=ast.Constant(value=None), orelse=orelse):
            return orelse
        case _:
            return value


def _resolve_field_chain(
    annotations: list[DeclaredAnnotation], fields: Sequence[str], contracts: DeclaredContracts
) -> list[DeclaredAnnotation]:
    current = annotations
    for field in fields:
        next_annotations: list[DeclaredAnnotation] = []
        for item in current:
            owners = _union_declared_classes(item, contracts)
            if owners is None or not owners:
                return []
            for owner in owners:
                declaration = contracts.model_fields(owner, inherited=True).get(field)
                if declaration is None:
                    return []
                next_annotations.append(DeclaredAnnotation(owner.unit, declaration.annotation))
        current = next_annotations
    return current


def _union_declared_classes(
    declared: DeclaredAnnotation, contracts: DeclaredContracts, depth: int = 0
) -> list[DeclaredClass] | None:
    unit = declared.unit
    classes: list[DeclaredClass] = []
    for member in contracts.semantics_for(unit).transparent_members(declared.expression):
        match member, contracts.alias_value(member, unit):
            case ast.Constant(value=None), _:
                continue
            case _, None:
                if (resolved := _union_class_type(contracts, member, unit)) is None:
                    return None
                classes.append(resolved)
            case _, alias if depth < _MAX_ALIAS_DEPTH:
                if (nested := _union_declared_classes(alias, contracts, depth + 1)) is None:
                    return None
                classes.extend(nested)
            case _:
                return None
    return classes


def _receiver_class(
    parameter: ast.arg, scope: ast.FunctionDef | ast.AsyncFunctionDef, contracts: DeclaredContracts
) -> DeclaredClass | None:
    owner = contracts.context.parents.get(scope)
    receiver = next(iter((*scope.args.posonlyargs, *scope.args.args)), None)
    if not isinstance(owner, ast.ClassDef) or parameter is not receiver or parameter.arg != "self":
        return None
    declared = _union_class_type(contracts, ast.Name(id=owner.name, ctx=ast.Load()))
    return declared if declared is not None and declared.declaration is owner else None


def _union_classes(declared: DeclaredAnnotation, contracts: DeclaredContracts, depth: int = 0) -> set[SymbolRef | None]:
    unit = declared.unit
    members: set[SymbolRef | None] = set()
    for member in contracts.semantics_for(unit).transparent_members(declared.expression):
        match member, contracts.alias_value(member, unit):
            case ast.Constant(value=None), _:
                pass
            case _, None:
                members.add(_class_symbol(member, contracts, unit))
            case _, alias if depth < _MAX_ALIAS_DEPTH:
                members |= _union_classes(alias, contracts, depth + 1)
            case _:
                members.add(None)
    return members


def _union_class_type(
    contracts: DeclaredContracts, expression: ast.expr, unit: SourceUnit | None = None
) -> DeclaredClass | None:
    if (found := contracts.class_type(expression, unit)) is not None:
        return found
    owner = unit or contracts.unit
    if owner is None or not _expression_unshadowed(contracts, expression, owner):
        return None
    summary = contracts.project.class_for(owner, expression)
    source = contracts.project.source_unit(summary.symbol.module) if summary is not None else None
    if source is None or source.tree is None or summary is None:
        return None
    declaration = _dataclass_or_final_declaration(source, summary.symbol.name, contracts)
    return DeclaredClass(source, declaration) if declaration is not None else None


def _expression_unshadowed(contracts: DeclaredContracts, expression: ast.expr, owner: SourceUnit) -> bool:
    root = expression
    while isinstance(root, ast.Attribute):
        root = root.value
    if not isinstance(root, ast.Name) or owner is not contracts.unit or expression not in contracts.context.parents:
        return True
    provenance = contracts.context.static_resource_provenance
    return isinstance(provenance.binding(root.id, expression), ast.alias | ast.ClassDef) and (
        root.id not in provenance.mutated
    )


def _dataclass_or_final_declaration(source: SourceUnit, name: str, contracts: DeclaredContracts) -> ast.ClassDef | None:
    if source.tree is None:
        return None
    declarations = [node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == name]
    if len(declarations) != 1:
        return None
    declaration = declarations[0]
    if declaration.keywords or sum(bound == name for bound, _ in _scope_bindings(source.tree.body)) != 1:
        return None
    imports = contracts.imports_for(source)
    for decorator in declaration.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if not (
            imports.resolves(target, sources=_TYPING_SOURCES, symbol="final")
            or imports.resolves(target, sources=_DATACLASS_SOURCES, symbol="dataclass")
        ):
            return None
    return declaration


def _class_symbol(
    expression: ast.expr, contracts: DeclaredContracts, unit: SourceUnit | None = None
) -> SymbolRef | None:
    declared = _union_class_type(contracts, expression, unit)
    if declared is None or declared.unit.module is None:
        return None
    return SymbolRef(declared.unit.module, declared.declaration.name)


def _assigns_enum_subset(
    node: ast.stmt, subject: ast.expr, coverage: _EnumCoverage, context: PythonFileContext, lookup: _EnumLookup
) -> bool:
    scope = context.parents.get(node)
    if not isinstance(subject, ast.Name) or not isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        return False
    match previous_statements(node, scope):
        case [*_, ast.Match(cases=cases)]:
            pass
        case _:
            return False
    targets: list[ast.Name] = []
    values: list[ast.expr] = []
    for case in cases:
        match case.body:
            case [ast.Assign(targets=[ast.Name() as target], value=value)] if target.id == subject.id:
                targets.append(target)
            case _:
                return False
        match value:
            case ast.IfExp(body=when_true, orelse=when_false):
                values.extend((when_true, when_false))
            case _:
                values.append(value)
    if set(context.runtime_bindings.lookup(scope, subject.id) or ()) != set(targets):
        return False
    members = [value for value in values if not (isinstance(value, ast.Constant) and value.value is None)]
    assigned = _enum_member_set(members, lookup)
    return assigned is not None and assigned.domain == coverage.domain and assigned.covered < coverage.domain.members


def _starts_elif_chain(node: ast.If, context: PythonFileContext) -> bool:
    match node.orelse:
        case [ast.If(col_offset=column)] if column == node.col_offset:
            pass
        case _:
            return False
    parent = context.parents.get(node)
    return not (isinstance(parent, ast.If) and parent.orelse == [node] and parent.col_offset == node.col_offset)


def _enum_comparison(test: ast.expr, lookup: _EnumLookup) -> _EnumComparison | None:
    match test:
        case ast.Compare(left=left, ops=[ast.Eq() | ast.Is()], comparators=[right]):
            right_member = _enum_member_set((right,), lookup)
            left_member = _enum_member_set((left,), lookup)
            if right_member is not None and left_member is None:
                return _EnumComparison(left, right_member)
            if left_member is not None and right_member is None:
                return _EnumComparison(right, left_member)
        case ast.Compare(
            left=left, ops=[ast.In()], comparators=[ast.Tuple(elts=elts) | ast.List(elts=elts) | ast.Set(elts=elts)]
        ):
            if (members := _enum_member_set(elts, lookup)) is not None:
                return _EnumComparison(left, members)
        case _:
            pass
    return None


def _enum_member_set(expressions: Iterable[ast.expr | None], lookup: _EnumLookup) -> _EnumCoverage | None:
    domain: _EnumDomain | None = None
    covered: set[str] = set()
    for expression in expressions:
        if not isinstance(expression, ast.Attribute):
            return None
        owner = lookup(expression.value)
        if owner is None or expression.attr not in owner.members or (domain is not None and owner != domain):
            return None
        domain = owner
        covered.add(expression.attr)
    return _EnumCoverage(domain, frozenset(covered)) if domain is not None else None
