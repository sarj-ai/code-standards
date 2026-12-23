import ast
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, final, override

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
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_MINIMUM_MEMBERS: Final = 2
_ENUM_BASES: Final = frozenset({"enum.Enum", "enum.StrEnum", "enum.IntEnum"})

_VERDICT = """\
from enum import StrEnum


class ProbeVerdict(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"
"""
_COPY = """\
from enum import StrEnum

from app.probes import ProbeVerdict


class ProbeRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PASSED = "passed"
    FAILED = "failed"
    INCONCLUSIVE = "inconclusive"


def finished(verdict: ProbeVerdict) -> ProbeRunStatus:
    return ProbeRunStatus(verdict.value)
"""
_COMPOSED = """\
from enum import StrEnum

from app.probes import ProbeVerdict


class ProbeProgress(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"


type ProbeRunStatus = ProbeProgress | ProbeVerdict
"""
_SHARED: Final[Mapping[str, str]] = {
    "pyproject.toml": '[project]\nname = "example"\n',
    "app/__init__.py": '"""Application."""\n',
    "app/probes.py": _VERDICT,
}


@final
class NoCopiedEnumMembers(ProjectRule):
    id = "no-copied-enum-members"
    code = "SARJ629"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Compose or reuse an imported enum instead of declaring an enum that repeats all of its members.",
        rationale=(
            "An enum that copies every member of an enum its module already imports keeps two lists of one domain "
            "in step by hand. Values cross between them only by value conversion, and a member added to the "
            "original is missing from the copy until that conversion fails at runtime."
        ),
        remediation=(
            "When the copy adds members, declare only the added members in their own enum and type the domain as "
            "the union of both enums. When it adds nothing, use the imported enum and delete the copy."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Compares two first-party classes whose only base is `enum.Enum`, `enum.StrEnum` or `enum.IntEnum`, "
                "the reported one in a non-test, non-generated module that imports the other. Every member of the "
                "imported enum, at least two, must appear in the reported enum with the same name and literal value."
            ),
            (
                "Enums with computed member values such as `auto()`, and copies that do not import the original, "
                "are not compared. A class that copies only some members is left to the enum-subset rules."
            ),
        ),
        examples={
            "copied-members": RuleExample(
                title="A run status repeats every probe verdict",
                outcome=ExampleOutcome.MATCH,
                files={**_SHARED, "app/runs.py": _COPY},
                focus_path="app/runs.py",
                expected_count=1,
                public=True,
            ),
            "composed": RuleExample(
                title="The run status adds its own members to the imported verdicts",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SHARED, "app/runs.py": _COMPOSED},
                focus_path="app/runs.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or not _production(context)
            or (unit := project.unit(context.path)) is None
            or unit.module is None
        ):
            return []
        imports = ImportIndex.from_tree(context.tree, module_scope_only=True)
        originals = [source for name in imports.bindings if (source := _imported_enum(project, unit, name)) is not None]
        findings: list[Diagnostic] = []
        for declared in context.tree.body if originals else ():
            if not isinstance(declared, ast.ClassDef) or context.suppressions.is_suppressed(declared.lineno, self.code):
                continue
            members = _members(declared, imports)
            original = None if members is None else _copied_original(members, originals, unit.module, declared.name)
            if members is None or original is None:
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    declared.lineno,
                    declared.col_offset + 1,
                    self.code,
                    _message(declared.name, members, original),
                    severity=Severity.ERROR,
                )
            )
        return findings


@dataclass(frozen=True, slots=True)
class _ImportedEnum:
    module: str
    name: str
    members: Mapping[str, object]


def _copied_original(
    members: Mapping[str, object], originals: Sequence[_ImportedEnum], module: str, name: str
) -> _ImportedEnum | None:
    return next(
        (
            original
            for original in originals
            if (original.module, original.name) != (module, name) and original.members.items() <= members.items()
        ),
        None,
    )


def _message(name: str, members: Mapping[str, object], original: _ImportedEnum) -> str:
    added = ", ".join(f"`{member}`" for member in sorted(members.keys() - original.members.keys()))
    advice = (
        f"declare only {added} in their own enum and use `{original.name} | <that enum>`"
        if added
        else f"use `{original.name}` instead of a copy"
    )
    return (
        f"`{name}` repeats all {len(original.members)} members of `{original.name}` from `{original.module}`, "
        f"which this module imports; {advice}."
    )


def _imported_enum(project: ProjectIndexSet, unit: SourceUnit, name: str) -> _ImportedEnum | None:
    summary = project.class_for(unit, ast.Name(id=name, ctx=ast.Load()))
    if summary is None or not summary.is_enum:
        return None
    source = project.source_unit(summary.symbol.module)
    if source is None or source.tree is None or source.module is None or is_test_path(source.path):
        return None
    declared = next(
        (node for node in source.tree.body if isinstance(node, ast.ClassDef) and node.name == summary.symbol.name),
        None,
    )
    if declared is None:
        return None
    members = _members(declared, ImportIndex.from_tree(source.tree, module_scope_only=True))
    return None if members is None else _ImportedEnum(source.module, declared.name, members)


def _members(declared: ast.ClassDef, imports: ImportIndex) -> dict[str, object] | None:
    if len(declared.bases) != 1 or imports.resolved_qualified_name(declared.bases[0]) not in _ENUM_BASES:
        return None
    members: dict[str, object] = {}
    for statement in declared.body:
        match statement:
            case (
                ast.Assign(targets=[ast.Name(id=member)], value=value)
                | ast.AnnAssign(target=ast.Name(id=member), value=ast.expr() as value)
            ) if not member.startswith("_"):
                if (literal := _literal_value(value)) is None:
                    return None
                members[member] = literal
            case _:
                continue
    return members if len(members) >= _MINIMUM_MEMBERS else None


@dataclass(frozen=True, slots=True)
class _MemberLiteral:
    value_type: type[object]
    value: object


def _literal_value(value: ast.expr) -> _MemberLiteral | None:
    match value:
        case ast.Constant(value=raw):
            return _MemberLiteral(type(raw), raw)
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int() | float() as raw)) if not isinstance(
            raw, bool
        ):
            negated = -raw
            return _MemberLiteral(type(negated), negated)
        case ast.UnaryOp(op=ast.UAdd(), operand=ast.Constant(value=int() | float() as raw)) if not isinstance(
            raw, bool
        ):
            positive = +raw
            return _MemberLiteral(type(positive), positive)
        case _:
            return None


def _production(context: PythonFileContext) -> bool:
    return not (context.generated or is_test_path(context.path) or is_test_support_path(context.path))
