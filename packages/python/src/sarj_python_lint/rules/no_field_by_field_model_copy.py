from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, ClassVar, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleFile,
    ExampleOutcome,
    ProjectRule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._paths import is_generated, is_test_path, is_test_support_path
from sarj_python_lint.rules._project_index import SymbolRef


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._project_index import ClassSummary, ProjectIndexSet, SourceUnit


_MINIMUM_FIELDS = 6
_MAX_ANCESTRY = 8
_MODEL_BASES = frozenset(
    {
        SymbolRef("pydantic", "BaseModel"),
        SymbolRef("pydantic.main", "BaseModel"),
        SymbolRef("pydantic", "RootModel"),
        SymbolRef("pydantic.root_model", "RootModel"),
    }
)
_FIELDS = ("canary", "selection", "description", "intent", "view", "error")
_MODEL = "from pydantic import BaseModel\n\n\nclass CanaryReportEntry(BaseModel):\n" + "".join(
    f"    {name}: str\n" for name in _FIELDS
)
_BAD = (
    "from dataclasses import dataclass\n\nfrom app.report import CanaryReportEntry\n\n\n"
    "@dataclass\nclass Entry:\n"
    + "".join(f"    {name}: str\n" for name in _FIELDS)
    + "\n    def snapshot(self) -> CanaryReportEntry:\n        return CanaryReportEntry(\n"
    + "".join(f"            {name}=self.{name},\n" for name in _FIELDS)
    + "        )\n"
)
_PACKAGE = ExampleFile.python("app/__init__.py", '"""Application."""\n')
_GOOD = _BAD.split("        return CanaryReportEntry(")[0] + (
    "        return CanaryReportEntry.model_validate(self, from_attributes=True)\n"
)


@final
class NoFieldByFieldModelCopy(ProjectRule):
    id = "no-field-by-field-model-copy"
    code = "SARJ772"
    documentation: ClassVar[RuleDocumentation | None] = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Project a model with from_attributes instead of copying six or more fields one by one.",
        rationale=(
            "A constructor call that copies every field as `name=source.name` restates the target's field list at "
            "the call site. A field added to both types is silently dropped until someone extends the copy, and "
            "two types that share every copied field are usually one type, or one embedded in the other."
        ),
        remediation=(
            "Use `Target.model_validate(source, from_attributes=True)`, which reads the same attributes and "
            "validates them; or embed the source type in the target, or merge the two types."
        ),
        category=RuleCategory.MAINTAINABILITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports a call to a first-party Pydantic model, by name, `cls` in one of its class methods, or a "
                "module attribute, whose ancestry in the project index reaches BaseModel or RootModel, when the call "
                "has no positional or `**` arguments and every keyword, at least six, is `name=source.name` with "
                "the same source expression."
            ),
            (
                "A call that adds or converts any field is skipped, because from_attributes cannot supply the extra "
                "value. Dataclasses, NamedTuples, third-party classes and plain functions are skipped. Tests and "
                "test support are skipped. Without a project index nothing is reported."
            ),
            (
                "There is no automatic fix: from_attributes validates, and it also reads defaulted target fields "
                "that the keyword call left out, so the two differ when the source carries such an attribute."
            ),
        ),
        examples=(
            RuleExample(
                example_id="snapshot-copies-every-field",
                title="A snapshot copies every field of a twin model",
                outcome=ExampleOutcome.MATCH,
                files=(_PACKAGE, ExampleFile.python("app/report.py", _MODEL), ExampleFile.python("app/entry.py", _BAD)),
                focus_path=PurePosixPath("app/entry.py"),
                expected_count=1,
                public=True,
            ),
            RuleExample(
                example_id="from-attributes",
                title="The snapshot validates the entry's attributes",
                outcome=ExampleOutcome.NO_MATCH,
                files=(
                    _PACKAGE,
                    ExampleFile.python("app/report.py", _MODEL),
                    ExampleFile.python("app/entry.py", _GOOD),
                ),
                focus_path=PurePosixPath("app/entry.py"),
                expected_count=0,
                public=True,
            ),
        ),
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or not _production(context.path, context.source)
            or (unit := project.unit(context.path)) is None
        ):
            return []
        findings: list[Diagnostic] = []
        for copy in _copies(context.tree):
            call = copy.call
            target = _target(project, unit, copy.owner, call.func)
            if target is None or context.suppressions.is_suppressed(call.lineno, self.code):
                continue
            source = ast.unparse(copy.source)
            findings.append(
                Diagnostic(
                    path=context.path,
                    line=call.lineno,
                    col=call.col_offset + 1,
                    code=self.code,
                    severity=Severity.WARNING,
                    message=(
                        f"`{target}(...)` copies {len(call.keywords)} fields one by one from `{source}`; use "
                        f"`{target}.model_validate({source}, from_attributes=True)`, or embed or merge the two types."
                    ),
                )
            )
        return findings


def _production(path: Path, source: str) -> bool:
    return not (path.suffix == ".pyi" or is_test_path(path) or is_test_support_path(path) or is_generated(path, source))


@dataclass(frozen=True, slots=True)
class _Copy:
    owner: ast.ClassDef | None
    call: ast.Call
    source: ast.expr


def _copies(tree: ast.Module) -> list[_Copy]:
    found: list[_Copy] = []
    pending: list[tuple[ast.AST, ast.ClassDef | None]] = [(tree, None)]
    while pending:
        node, owner = pending.pop()
        if isinstance(node, ast.Call) and (source := _copied_source(node)) is not None:
            found.append(_Copy(owner, node, source))
        inner = node if isinstance(node, ast.ClassDef) else owner
        pending.extend((child, inner) for child in ast.iter_child_nodes(node))
    return sorted(found, key=lambda copy: (copy.call.lineno, copy.call.col_offset))


def _copied_source(call: ast.Call) -> ast.expr | None:
    if call.args or len(call.keywords) < _MINIMUM_FIELDS:
        return None
    sources: dict[str, ast.expr] = {}
    for keyword in call.keywords:
        match keyword:
            case ast.keyword(arg=str() as name, value=ast.Attribute(value=source, attr=attr)) if attr == name:
                sources[ast.dump(source)] = source
            case _:
                return None
    return next(iter(sources.values())) if len(sources) == 1 else None


def _target(project: ProjectIndexSet, unit: SourceUnit, owner: ast.ClassDef | None, func: ast.expr) -> str | None:
    match func:
        case ast.Name(id="cls") if owner is not None:
            expression: ast.expr = ast.Name(id=owner.name, ctx=ast.Load())
        case ast.Name() | ast.Attribute():
            expression = func
        case _:
            return None
    summary = project.class_for(unit, expression)
    if summary is None or not _model_ancestry(project, summary, _MAX_ANCESTRY):
        return None
    return ast.unparse(expression)


def _model_ancestry(project: ProjectIndexSet, summary: ClassSummary, depth: int) -> bool:
    if depth == 0:
        return False
    for base in summary.bases:
        if base in _MODEL_BASES:
            return True
        unit = project.source_unit(base.module)
        parent = project.class_for(unit, ast.Name(id=base.name, ctx=ast.Load())) if unit is not None else None
        if parent is not None and _model_ancestry(project, parent, depth - 1):
            return True
    return False
