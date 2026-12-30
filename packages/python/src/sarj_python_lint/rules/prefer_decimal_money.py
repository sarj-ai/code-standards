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
from sarj_python_lint.rules._annotation_origins import AnnotationOrigins
from sarj_python_lint.rules._ast_index import walk as walk_ast
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._comments import split_identifier
from sarj_python_lint.rules._declared_contracts import DeclaredClass, DeclaredContracts
from sarj_python_lint.rules._imports import TYPING_SOURCES
from sarj_python_lint.rules._paths import is_test_path
from sarj_python_lint.rules._value_models import value_model


if TYPE_CHECKING:
    from collections.abc import Container, Iterator

    from sarj_python_lint._file_context import PythonFileContext

_MONEY_ROLES = frozenset(
    {
        "amount",
        "balance",
        "price",
        "fee",
        "fees",
        "cost",
        "salary",
        "payment",
        "refund",
        "deposit",
        "withdrawal",
        "installment",
        "premium",
        "principal",
        "profit",
        "interest",
    }
)
_CURRENCY_SUFFIXES = frozenset({"usd", "sar", "aed", "eur", "gbp", "cents", "halalas"})
_NON_MONEY_ROLES = frozenset({"count", "rate", "pct", "percent", "ratio", "id", "type"})
_PYDANTIC_FLOAT_ALIASES = frozenset(
    {
        f"{module}.{name}"
        for module in ("pydantic", "pydantic.types")
        for name in (
            "FiniteFloat",
            "NegativeFloat",
            "NonNegativeFloat",
            "NonPositiveFloat",
            "PositiveFloat",
            "StrictFloat",
        )
    }
)
_PYDANTIC_CONFLOAT = frozenset({"pydantic.confloat", "pydantic.types.confloat"})
_MESSAGE = "Use Decimal or a money type for this monetary value to avoid binary rounding."
_COMBINED_MESSAGE = (
    "This float amount is added to, subtracted from or compared with another amount, so binary rounding reaches "
    "the total or the check; take `Decimal` (the repository's `Money`/`Amount` type) and keep it end to end."
)


@final
class PreferDecimalMoney(ProjectRule):
    id = "prefer-decimal-money"
    code = "SARJ611"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Carry monetary amounts as Decimal or a money type, not float.",
        rationale="Binary floating-point arithmetic can round monetary amounts and make totals disagree with their component transactions.",
        remediation="Use Decimal or a dedicated money type and preserve the agreed serialization format at the boundary. Integer minor units are also valid when the contract defines them.",
        category=RuleCategory.CORRECTNESS,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Checks annotated function parameters and returns, plus fields on module-level classes proven to be Pydantic models, dataclasses or TypedDicts. Monetary role names and currency suffixes are a naming heuristic, so ambiguous names and generated files and tests are excluded.",
            "A model field ending in `Amount`, such as `sourceAmount`, also qualifies when the model declares the matching `sourceCurrency` field.",
            "Looks for builtin float and import-proven Pydantic binary float aliases (`FiniteFloat`, `PositiveFloat`, `NonNegativeFloat`, `NegativeFloat`, `NonPositiveFloat`, `StrictFloat`, `confloat`) through transparent annotation wrappers, including Optional and Annotated. It does not infer monetary roles from values or change arithmetic and serialization automatically.",
            "At the same field, this warning takes precedence over the generic SARJ530 numeric advice. An exact suppression of the money warning preserves the generic advice.",
            "Skips parameters and returns of `@override` methods, whose signature belongs to the overridden base API.",
        ),
        examples={
            "float-purchase-price": RuleExample(
                title="A purchase price uses binary floating point",
                outcome=ExampleOutcome.MATCH,
                files={
                    "app/deals.py": "from pydantic import BaseModel\nclass Deal(BaseModel):\n    purchase_price: float\n"
                },
                focus_path="app/deals.py",
                expected_count=1,
                public=True,
            ),
            "decimal-purchase-price": RuleExample(
                title="A purchase price uses decimal arithmetic",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    "app/deals.py": "from decimal import Decimal\nfrom pydantic import BaseModel\n"
                    "class Deal(BaseModel):\n    purchase_price: Decimal\n"
                },
                focus_path="app/deals.py",
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        tree = context.tree
        if tree is None or context.generated or context.has_wildcard_import or is_test_path(context.path):
            return []
        if "float" not in context.source and "Float" not in context.source:
            return []
        annotations = list(_monetary_annotations(tree, context))
        if not annotations:
            return []
        facts = AnnotationOrigins(context)
        combined = _combined_parameters(context)
        return [
            Diagnostic(
                context.path,
                location.lineno,
                location.col_offset + 1,
                self.code,
                _COMBINED_MESSAGE if location in combined else _MESSAGE,
                severity=Severity.ERROR,
            )
            for location in annotations
            if not context.suppressions.is_suppressed(location.lineno, self.code)
            and _is_float(location, context, facts)
        ]


def _monetary_annotations(tree: ast.Module, context: PythonFileContext) -> Iterator[ast.AnnAssign | ast.expr]:
    overrides = {
        function
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef)
        if any(
            context.imports.resolves(item, sources=TYPING_SOURCES, symbol="override")
            for item in function.decorator_list
        )
    }
    inherited = {
        argument for function in overrides for argument in walk_ast(function.args) if isinstance(argument, ast.arg)
    }
    for argument in context.nodes(ast.arg):
        if argument.annotation is not None and _monetary_role(argument.arg) and argument not in inherited:
            yield argument.annotation
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if function.returns is not None and _monetary_role(function.name) and function not in overrides:
            yield function.returns
    yield from _monetary_model_fields(tree, context)


def _monetary_model_fields(tree: ast.Module, context: PythonFileContext) -> Iterator[ast.AnnAssign]:
    candidates = [
        declaration
        for declaration in tree.body
        if isinstance(declaration, ast.ClassDef)
        and any(
            isinstance(field, ast.AnnAssign)
            and isinstance(field.target, ast.Name)
            and (_monetary_role(field.target.id) or field.target.id.endswith("Amount"))
            for field in declaration.body
        )
    ]
    if not candidates:
        return
    contracts = DeclaredContracts(context)
    if contracts.unit is None:
        return
    for declaration in candidates:
        model = DeclaredClass(contracts.unit, declaration)
        if value_model(model, contracts, include_typed_dict=True):
            fields = contracts.model_fields(model)
            yield from (field for name, field in fields.items() if _monetary_field(name, fields))


def _monetary_field(name: str, fields: Container[str]) -> bool:
    return _monetary_role(name) or (
        name.endswith("Amount")
        and f"{name.removesuffix('Amount')}Currency" in fields
        and _NON_MONEY_ROLES.isdisjoint(split_identifier(name))
    )


def _combined_parameters(context: PythonFileContext) -> frozenset[ast.expr]:
    combined: set[ast.expr] = set()
    for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
        if money := _money_parameters(function):
            combined.update(
                money[operand.id]
                for node in walk_ast(function)
                for operand in _money_operands(node)
                if isinstance(operand, ast.Name) and operand.id in money
            )
    return frozenset(combined)


def _money_parameters(function: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, ast.expr]:
    return {
        argument.arg: argument.annotation
        for argument in walk_ast(function.args)
        if isinstance(argument, ast.arg) and argument.annotation is not None and _monetary_role(argument.arg)
    }


def _money_operands(node: ast.AST) -> list[ast.expr]:
    match node:
        case ast.BinOp(op=ast.Add() | ast.Sub(), left=left, right=right) | ast.Compare(left=left, comparators=[right]):
            names = [terminal_name(left), terminal_name(right)]
        case _:
            return []
    distinct = names[0] != names[1]
    return [left, right] if distinct and all(name is not None and _monetary_role(name) for name in names) else []


def _monetary_role(name: str) -> bool:
    tokens = name.lower().strip("_").split("_")
    suffix = tokens[-1]
    return _NON_MONEY_ROLES.isdisjoint(tokens) and (
        suffix in _MONEY_ROLES or (len(tokens) > 1 and suffix in _CURRENCY_SUFFIXES)
    )


def _is_float(location: ast.AnnAssign | ast.expr, context: PythonFileContext, facts: AnnotationOrigins) -> bool:
    match location:
        case ast.AnnAssign(annotation=annotation):
            pass
        case _:
            annotation = location
    members = [
        member
        for member in context.annotation_semantics.transparent_members(annotation)
        if not (isinstance(member, ast.Constant) and member.value is None)
    ]
    return bool(members) and all(_is_binary_float_member(member, annotation, facts) for member in members)


def _is_binary_float_member(member: ast.expr, annotation: ast.expr, facts: AnnotationOrigins) -> bool:
    if facts.builtin(member, "float", annotation):
        return True
    if isinstance(member, ast.Call):
        return facts.qualified(member.func, annotation) in _PYDANTIC_CONFLOAT
    qualified = facts.qualified(member, annotation)
    return qualified == "builtins.float" or qualified in _PYDANTIC_FLOAT_ALIASES
