from __future__ import annotations

import ast
from collections import defaultdict
from dataclasses import replace
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import closed_enum_class
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._project_index import ProjectIndexSet, SymbolRef


if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._analysis_session import AnalysisSession


_CONSTRUCTORS = frozenset({"frozenset", "set", "tuple"})
_MIN_COPIES = 2
_MIN_MEMBERS = 2
_MIN_ENUM_MEMBERS = 4
_TERMINAL = "frozenset({CallStatus.COMPLETED, CallStatus.FAILED, CallStatus.TIMEOUT})\n"
_SHARED_FILES: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/call_store.py": "from enum import StrEnum\n\n"
    "class CallStatus(StrEnum):\n    QUEUED = 'queued'\n    DIALING = 'dialing'\n    COMPLETED = 'completed'\n"
    "    FAILED = 'failed'\n    TIMEOUT = 'timeout'\n\n"
    "TERMINAL_STATUSES = " + _TERMINAL,
}


class _Domain(NamedTuple):
    enum: SymbolRef
    members: frozenset[str]


class _Subset(NamedTuple):
    module: str
    name: str
    path: Path
    line: int
    col: int
    domain: _Domain


_PROJECT_FINDINGS: WeakKeyDictionary[ProjectIndexSet, Mapping[Path, tuple[Diagnostic, ...]]] = WeakKeyDictionary()


@final
class NoDuplicateEnumSubset(ProjectRule):
    id = "no-duplicate-enum-subset"
    code = "SARJ795"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Declare each named subset of an enum once.",
        rationale="Two constants that list the same enum members drift when a member is added: one copy is updated, the other keeps the old set, and nothing forces a decision about the new member.",
        remediation="Keep one declaration beside the enum and import it. Better, classify members with an exhaustive `match` function or property on the enum so a new member fails type checking.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Compares module-level constants in non-test, non-generated modules of the analyzed project: a name assigned once, optionally annotated, to a set, tuple or list display or to `frozenset`, `set` or `tuple` of one display. A name that is rebound, or a mutable set or list whose attributes or items are used in its module, is skipped.",
            "Every element must be a member of one first-party enum with a direct standard enum base and literal members, resolved through imports and one re-export. Starred elements, set arithmetic, comprehensions, mixed enums and unresolved or third-party enums are skipped.",
            "The set must hold at least two members, be a proper subset, and belong to an enum with at least four members. Another constant must list the same members of the same enum.",
            "The constant in the enum's own module is treated as the shared one and every other copy is reported. When no copy is in the enum's module, every copy is reported.",
            "An `in` or `not in` test against such a display is an inline copy. It is reported when a constant lists the same members, or when the same members are spelled inline at least twice. A constant is never reported because of inline copies alone.",
        ),
        examples={
            "repeated-terminal-statuses": RuleExample(
                scenario="terminal-call-statuses",
                title="A consumer repeats the terminal statuses declared beside the enum",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_SHARED_FILES,
                    "app/failure_canary.py": "from app.call_store import CallStatus\n\n_TERMINAL = " + _TERMINAL,
                },
                focus_path="app/failure_canary.py",
                expected_count=1,
                public=True,
            ),
            "imported-terminal-statuses": RuleExample(
                scenario="terminal-call-statuses",
                title="The consumer imports the terminal statuses",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    **_SHARED_FILES,
                    "app/failure_canary.py": "from app.call_store import TERMINAL_STATUSES, CallStatus\n\n"
                    "def finished(status: CallStatus) -> bool:\n    return status in TERMINAL_STATUSES\n",
                },
                focus_path="app/failure_canary.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = context.session.project or ProjectIndexSet.single(context.path, context.source)
        if (
            (unit := project.unit(context.path)) is None
            or unit.module is None
            or is_test_path(unit.path)
            or not (
                local := tuple(_unit_subsets(PythonFileContext(unit.path, unit.source, context.session), unit.module))
            )
        ):
            return []
        findings = _findings_for_unit(project, context.session, unit.path, local)
        return [replace(finding, path=context.path) for finding in findings]


_DOMAIN_BATCH_THRESHOLD = 16


def _findings_for_unit(
    project: ProjectIndexSet,
    session: AnalysisSession,
    path: Path,
    local: Sequence[_Subset],
) -> tuple[Diagnostic, ...]:
    if (cached := _PROJECT_FINDINGS.get(project)) is not None:
        return cached.get(path, ())
    domains = frozenset(item.domain for item in local)
    if len(domains) > _DOMAIN_BATCH_THRESHOLD or any(
        not member.isascii() for domain in domains for member in domain.members
    ):
        return _project_findings(project, session).get(path, ())
    groups = _domain_groups(project, session, domains)
    findings = [
        finding
        for copies in groups.values()
        if len(copies) >= _MIN_COPIES
        for finding in _repeats(sorted(copies))
        if finding.path == path
    ]
    return tuple(sorted(findings, key=lambda item: (item.line, item.col)))


def _domain_groups(
    project: ProjectIndexSet, session: AnalysisSession, domains: frozenset[_Domain]
) -> dict[_Domain, list[_Subset]]:
    groups: defaultdict[_Domain, list[_Subset]] = defaultdict(list)
    domain_tokens = tuple(tuple(domain.members) for domain in domains)
    for unit in project.source_units:
        if (
            unit.module is None
            or is_test_path(unit.path)
            or not any(project.unit_may_contain_all(unit, members) for members in domain_tokens)
            or unit.tree is None
            or not _has_candidate_subset(unit.tree)
        ):
            continue
        for subset in _unit_subsets(PythonFileContext(unit.path, unit.source, session), unit.module):
            if subset.domain in domains:
                groups[subset.domain].append(subset)
    return dict(groups)


def _has_candidate_subset(tree: ast.Module) -> bool:
    for statement in tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name()], value=value)
                | ast.AnnAssign(target=ast.Name(), value=ast.expr() as value)
            ) if _elements(value):
                return True
            case _:
                pass
    for node in walk_ast(tree):
        if isinstance(node, ast.Compare):
            for operator, right in zip(node.ops, node.comparators, strict=True):
                if isinstance(operator, ast.In | ast.NotIn) and _elements(right):
                    return True
    return False


def _project_findings(project: ProjectIndexSet, session: AnalysisSession) -> Mapping[Path, tuple[Diagnostic, ...]]:
    if (cached := _PROJECT_FINDINGS.get(project)) is not None:
        return cached
    groups: defaultdict[_Domain, list[_Subset]] = defaultdict(list)
    for unit in project.source_units:
        if unit.module is None or is_test_path(unit.path) or unit.tree is None or not _has_candidate_subset(unit.tree):
            continue
        for subset in _unit_subsets(PythonFileContext(unit.path, unit.source, session), unit.module):
            groups[subset.domain].append(subset)
    findings: defaultdict[Path, list[Diagnostic]] = defaultdict(list)
    for copies in groups.values():
        for finding in _repeats(sorted(copies)) if len(copies) >= _MIN_COPIES else ():
            findings[finding.path].append(finding)
    built = _PROJECT_FINDINGS[project] = {
        path: tuple(sorted(items, key=lambda item: (item.line, item.col))) for path, items in findings.items()
    }
    return built


def _repeats(copies: Sequence[_Subset]) -> Iterator[Diagnostic]:
    enum = copies[0].domain.enum
    named = [copy for copy in copies if copy.name]
    inline = [copy for copy in copies if not copy.name]
    owner = next((copy for copy in named if copy.module == enum.module), None)
    if len(named) >= _MIN_COPIES:
        yield from _named_repeats(named, owner, enum)
    shared = owner or next(iter(named), None)
    if shared is not None:
        for copy in inline:
            yield _warning(
                copy,
                f"This inline set repeats `{shared.module}.{shared.name}`: the same `{enum.name}` members. "
                "Import that constant.",
            )
    elif len(inline) >= _MIN_COPIES:
        for copy in inline:
            yield _warning(
                copy,
                f"The same `{enum.name}` members are spelled inline more than once. "
                f"Declare the subset once beside `{enum.name}` and import it.",
            )


def _named_repeats(named: Sequence[_Subset], owner: _Subset | None, enum: SymbolRef) -> Iterator[Diagnostic]:
    advice = "Import that constant." if owner else f"Declare the subset once beside `{enum.name}` and import it."
    for copy in named:
        if copy is not owner:
            if (other := owner or next((item for item in named if item is not copy), None)) is None:
                continue
            yield _warning(
                copy,
                f"Constant `{copy.name}` repeats `{other.module}.{other.name}`: the same `{enum.name}` members. {advice}",
            )


def _warning(copy: _Subset, message: str) -> Diagnostic:
    return Diagnostic(copy.path, copy.line, copy.col, NoDuplicateEnumSubset.code, message, severity=Severity.ERROR)


def _unit_subsets(context: PythonFileContext, module: str) -> Iterator[_Subset]:
    if context.tree is None or context.generated:
        return
    contracts = DeclaredContracts(context)
    for statement in context.tree.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name() as target], value=value)
                | ast.AnnAssign(target=ast.Name() as target, value=ast.expr() as value)
            ):
                elements = _elements(value)
                if elements and _stable(target, value, context) and (domain := _domain(elements, contracts)):
                    yield _Subset(module, target.id, context.path, target.lineno, target.col_offset + 1, domain)
            case _:
                pass
    for comparison in context.nodes(ast.Compare):
        for operator, right in zip(comparison.ops, comparison.comparators, strict=True):
            match operator:
                case ast.In() | ast.NotIn():
                    elements = _elements(right)
                case _:
                    elements = []
            if elements and (domain := _domain(elements, contracts)):
                yield _Subset(module, "", context.path, right.lineno, right.col_offset + 1, domain)


def _elements(value: ast.expr) -> list[ast.Attribute]:
    match value:
        case ast.Call(func=ast.Name(id=name), args=[display], keywords=[]) if name in _CONSTRUCTORS:
            pass
        case display:
            pass
    match display:
        case ast.Set(elts=items) | ast.Tuple(elts=items) | ast.List(elts=items):
            members = [item for item in items if isinstance(item, ast.Attribute)]
            return members if len(members) == len(items) else []
        case _:
            return []


def _stable(target: ast.Name, value: ast.expr, context: PythonFileContext) -> bool:
    inventory = context.binding_inventory
    names = inventory.bindings.get(context.tree, {})
    if names.get(target.id) != (target,) or target.id in inventory.external_bindings or context.dynamic_namespace:
        return False
    match value:
        case ast.Tuple():
            return True
        case ast.Call(func=ast.Name(id=name)) if name in names:
            return False
        case ast.Call(func=ast.Name(id="frozenset" | "tuple")):
            return True
        case _:
            return not any(
                isinstance(context.parents.get(read), ast.Attribute | ast.Subscript)
                for read in inventory.reads.get(target.id, ())
            )


def _domain(elements: Sequence[ast.Attribute], contracts: DeclaredContracts) -> _Domain | None:
    enum = closed_enum_class(elements[0].value, contracts)
    if enum is None or enum.declared.unit.module is None or len(enum.members) < _MIN_ENUM_MEMBERS:
        return None
    members = frozenset(item.attr for item in elements)
    if not (_MIN_MEMBERS <= len(members) < len(enum.members) and members <= enum.members):
        return None
    for item in elements[1:]:
        other = closed_enum_class(item.value, contracts)
        if other is None or other.declared.declaration is not enum.declared.declaration:
            return None
    return _Domain(SymbolRef(enum.declared.unit.module, enum.declared.declaration.name), members)
