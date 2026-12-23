from __future__ import annotations

import ast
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
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._declared_contracts import DeclaredClass


_PATH = "app/onboarding.py"
_BAD = (
    "from pydantic import BaseModel\n\n\nclass ProfileArgs(BaseModel):\n    invitation_code: str | None = None\n\n\n"
    "class CreateProfileRequest(BaseModel):\n    invitation_code: str | None = None\n\n\n"
    "def build(args: ProfileArgs) -> CreateProfileRequest:\n"
    "    return CreateProfileRequest(invitation_code=str(args.invitation_code))\n"
)
_GOOD = _BAD.replace("str(args.invitation_code)", "args.invitation_code")
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.Module)


@final
class NoStringifiedOptional(ProjectRule):
    id = "no-stringified-optional"
    code = "SARJ711"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="An optional value must not be stringified into a model field or stored value.",
        rationale="`str(None)` is the text 'None'. Stringifying an optional value that feeds a request model or a stored mapping sends or stores that text as if it were a real value.",
        remediation="Pass the optional value through to a `T | None` field, or branch on None before converting it.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Reports `str(x)` and `f'{x}'` where x is a parameter or annotated local declared `T | None`, or an attribute of such a value whose source-resolved model or dataclass field is declared `T | None`.",
            "The text must reach a keyword argument of a source-resolved class constructor or a dict literal value, directly or through one local name.",
            "Abstains when the enclosing function compares x with None, tests its truthiness, matches on it, or rebinds it.",
            "Tests and generated files are excluded.",
        ),
        examples={
            "stringified-optional": RuleExample(
                title="A missing invitation code is sent as the text 'None'",
                outcome=ExampleOutcome.MATCH,
                files={_PATH: _BAD},
                focus_path=_PATH,
                expected_count=1,
                public=True,
            ),
            "optional-passed-through": RuleExample(
                title="The optional invitation code reaches the request unchanged",
                outcome=ExampleOutcome.NO_MATCH,
                files={_PATH: _GOOD},
                focus_path=_PATH,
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
        findings: list[Diagnostic] = []
        for node in (*context.nodes(ast.Call), *context.nodes(ast.JoinedStr)):
            value = _stringified(node, context)
            if (
                value is None
                or not _optional(value, contracts)
                or _narrowed(value, context)
                or not _reaches_sink(node, context, contracts)
                or context.suppressions.is_suppressed(node.lineno, self.code)
            ):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    node.lineno,
                    node.col_offset + 1,
                    self.code,
                    f"`{ast.unparse(node)}` turns a missing `{ast.unparse(value)}` into the text 'None'; pass the optional value through or branch on None first.",
                    severity=Severity.ERROR,
                )
            )
        return findings


def _stringified(node: ast.Call | ast.JoinedStr, context: PythonFileContext) -> ast.Name | ast.Attribute | None:
    match node:
        case (
            ast.Call(func=ast.Name(id="str"), args=[ast.Name() | ast.Attribute() as value], keywords=[])
            | ast.Call(
                func=ast.Name(id="str"),
                args=[],
                keywords=[ast.keyword(arg="object", value=ast.Name() | ast.Attribute() as value)],
            )
        ) if context.module_imports.builtin_is_unshadowed("str"):
            return value
        case ast.JoinedStr(
            values=[
                ast.FormattedValue(value=ast.Name() | ast.Attribute() as value, conversion=-1 | 115, format_spec=None)
            ]
        ):
            return value
        case _:
            return None


def _optional(value: ast.Name | ast.Attribute, contracts: DeclaredContracts) -> bool:
    match value:
        case ast.Name(id=name):
            return _nullable(_declared_annotation(name, value, contracts.context), contracts, None)
        case ast.Attribute(value=owner, attr=attr):
            if (model := contracts.value(owner)) is None:
                return False
            field = contracts.model_fields(model, inherited=True).get(attr)
            return field is not None and _nullable(field.annotation, contracts, model)


def _declared_annotation(name: str, value: ast.Name, context: PythonFileContext) -> ast.expr | None:
    binding = context.static_resource_provenance.binding(name, value)
    match binding, context.parents.get(binding) if binding is not None else None:
        case ast.arg(annotation=annotation), _:
            return annotation
        case _, ast.AnnAssign(target=target, annotation=annotation) if target is binding:
            return annotation
        case _:
            return None


def _nullable(annotation: ast.expr | None, contracts: DeclaredContracts, model: DeclaredClass | None) -> bool:
    if annotation is None:
        return False
    semantics = contracts.context.annotation_semantics if model is None else contracts.semantics_for(model.unit)
    members = semantics.transparent_members(annotation)
    return len(members) > 1 and any(isinstance(member, ast.Constant) and member.value is None for member in members)


def _narrowed(value: ast.expr, context: PythonFileContext) -> bool:
    text = ast.unparse(value)
    return any(text in _tested_texts(node) for node in walk_ast(_scope(value, context)))


def _tested_texts(node: ast.AST) -> set[str]:
    match node:
        case ast.Compare(left=left, comparators=[right]):
            return {ast.unparse(left), ast.unparse(right)}
        case ast.If(test=test) | ast.IfExp(test=test) | ast.While(test=test) | ast.Assert(test=test):
            return {ast.unparse(item) for item in walk_ast(test) if isinstance(item, ast.Name | ast.Attribute)}
        case ast.Match(subject=subject):
            return {ast.unparse(item) for item in walk_ast(subject) if isinstance(item, ast.Name | ast.Attribute)}
        case ast.BoolOp(values=items) | ast.Assign(targets=items):
            return {ast.unparse(item) for item in items}
        case ast.AnnAssign(target=target, value=ast.expr()):
            return {ast.unparse(target)}
        case _:
            return set()


def _scope(node: ast.AST, context: PythonFileContext) -> ast.AST:
    current: ast.AST | None = node
    while current is not None and not isinstance(current, _SCOPES):
        current = context.parents.get(current)
    return current if current is not None else node


def _reaches_sink(node: ast.AST, context: PythonFileContext, contracts: DeclaredContracts) -> bool:
    match context.parents.get(node):
        case (
            ast.Assign(targets=[ast.Name(id=name) as target], value=assigned)
            | ast.AnnAssign(target=ast.Name(id=name) as target, value=assigned)
        ) if assigned is node:
            return any(
                _sink(read, context, contracts)
                for read in context.static_resource_provenance.binding_reads(name, target)
            )
        case _:
            return _sink(node, context, contracts)


def _sink(node: ast.AST, context: PythonFileContext, contracts: DeclaredContracts) -> bool:
    match parent := context.parents.get(node):
        case ast.Dict(values=values):
            return any(item is node for item in values)
        case ast.keyword(value=value) if value is node:
            match context.parents.get(parent):
                case ast.Call(func=func) as call:
                    return contracts.class_type(func, at=call) is not None
                case _:
                    return False
        case _:
            return False
