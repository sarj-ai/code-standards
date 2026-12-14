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
from sarj_python_lint.rules._declared_contracts import DeclaredContracts
from sarj_python_lint.rules._enum_declarations import class_enum_members, stdlib_enum_base
from sarj_python_lint.rules._paths import is_test_path


if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from sarj_python_lint._file_context import PythonFileContext


_PYDANTIC = frozenset({"pydantic", "pydantic.functional_validators", "pydantic.class_validators", "pydantic.v1"})
_ENUM_BASES = frozenset({"Enum", "StrEnum", "IntEnum"})
_VALIDATION_HTTP_CODES = frozenset({400, 422})
_VALIDATION_HTTP_NAMES = frozenset(
    {
        "BAD_REQUEST",
        "UNPROCESSABLE_ENTITY",
        "UNPROCESSABLE_CONTENT",
        "HTTP_400_BAD_REQUEST",
        "HTTP_422_UNPROCESSABLE_ENTITY",
        "HTTP_422_UNPROCESSABLE_CONTENT",
    }
)
_SELF_PARAMS = frozenset({"self", "cls"})

_ENUM = """\
from enum import StrEnum


class Provider(StrEnum):
    ZOHO = "zoho"
    HUBSPOT = "hubspot"
    SALLA = "salla"
"""

_MATCH = (
    _ENUM
    + """

def delete_token(provider: Provider) -> str:
    if provider is Provider.SALLA:
        raise ValueError("Salla tokens are removed by uninstalling the app")
    return provider.value
"""
)

_NO_MATCH = (
    _ENUM
    + """
from typing import Literal

DeletableProvider = Literal[Provider.ZOHO, Provider.HUBSPOT]


def delete_token(provider: DeletableProvider) -> str:
    return provider.value
"""
)


class _EnumSubsetCheck(NamedTuple):
    target: str
    enum_name: str
    members: str


class _Rejection(NamedTuple):
    node: ast.If
    check: _EnumSubsetCheck


class _ResolvedMember(NamedTuple):
    enum_name: str
    member_name: str
    all_members: frozenset[str]


@final
class NoImperativeEnumSubsetRejection(ProjectRule):
    id = "no-imperative-enum-subset-rejection"
    code = "SARJ698"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Narrow the input contract instead of rejecting specific enum members imperatively.",
        rationale=(
            "Accepting a broad `Enum`/`StrEnum` parameter or request model field and immediately rejecting specific "
            "members with `ValueError` or HTTP 400/422 means the declared type admits values the boundary does not "
            "support. Callers and generated OpenAPI/Zod schemas cannot see the narrowed domain until runtime."
        ),
        remediation=(
            "Declare a dedicated subset `StrEnum`, `Literal[...]` alias, or discriminated union on the parameter or "
            "Pydantic input model so forbidden variants are rejected declaratively at parse and type-check time."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            "Only inspects entry-guard `if` statements (before subsequent handler logic) on annotated parameters other than `self` and `cls` whose body ends in `raise ValueError(...)` or `raise HTTPException(status_code=400|422, ...)`.",
            "Compares `<param>` or `<param>.<field>` against resolved first-party `Enum`/`StrEnum`/`IntEnum` members forming a proper subset of the enum.",
            "Dedicated single-guard validation helpers without subsequent logic, `409 Conflict` runtime state rejections, Pydantic validator methods, tests, and generated files are skipped.",
        ),
        examples={
            "imperative-enum-rejection": RuleExample(
                scenario="enum-subset-rejection",
                title="A handler accepts the full enum and rejects one member imperatively",
                outcome=ExampleOutcome.MATCH,
                files={"app/tokens.py": _MATCH},
                focus_path="app/tokens.py",
                expected_count=1,
                public=True,
            ),
            "narrowed-input-contract": RuleExample(
                scenario="enum-subset-rejection",
                title="The parameter type narrows to the supported enum subset",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/tokens.py": _NO_MATCH},
                focus_path="app/tokens.py",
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
        diagnostics: list[Diagnostic] = []
        for function in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            if _is_validator(function, context):
                continue
            for rejection in _function_rejections(function, contracts):
                if context.suppressions.is_suppressed(rejection.node.lineno, self.code):
                    continue
                check = rejection.check
                diagnostics.append(
                    Diagnostic(
                        context.path,
                        rejection.node.lineno,
                        rejection.node.col_offset + 1,
                        self.code,
                        f"`{check.target}` rejects `{check.enum_name}` members ({check.members}) imperatively at "
                        "runtime instead of narrowing the input contract. Declare a subset `StrEnum`, `Literal[...]`, "
                        "or discriminated union on the parameter or input model so forbidden variants fail "
                        "declaratively at parse time.",
                        severity=Severity.ERROR,
                    )
                )
        return diagnostics


def _is_validator(function: ast.FunctionDef | ast.AsyncFunctionDef, context: PythonFileContext) -> bool:
    for item in function.decorator_list:
        match item:
            case ast.Call(func=target):
                pass
            case _:
                target = item
        if context.imports.resolved_symbol(target, sources=_PYDANTIC):
            return True
    return False


def _function_rejections(
    function: ast.FunctionDef | ast.AsyncFunctionDef, contracts: DeclaredContracts
) -> Iterator[_Rejection]:
    typed_params = _typed_boundary_params(function)
    if not typed_params:
        return
    body = _strip_leading_docstring(function.body)
    prefix_guards: list[ast.If] = []
    index = 0
    while index < len(body):
        statement = body[index]
        match statement:
            case ast.If(body=inner, orelse=[]) if bool(inner) and isinstance(inner[-1], ast.Raise):
                prefix_guards.append(statement)
                index += 1
            case _:
                break
    if index >= len(body):
        return
    for guard in prefix_guards:
        if not _raises_validation_error(guard.body[-1]):
            continue
        check = _enum_subset_comparison(guard.test, typed_params, contracts)
        if check is not None:
            yield _Rejection(guard, check)


def _typed_boundary_params(function: ast.FunctionDef | ast.AsyncFunctionDef) -> frozenset[str]:
    all_args = (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    return frozenset(arg.arg for arg in all_args if arg.annotation is not None and arg.arg not in _SELF_PARAMS)


def _strip_leading_docstring(body: list[ast.stmt]) -> list[ast.stmt]:
    if not body:
        return body
    match body[0]:
        case ast.Expr(value=ast.Constant(value=str())):
            return body[1:]
        case _:
            return body


def _raises_validation_error(statement: ast.stmt) -> bool:
    match statement:
        case ast.Raise(exc=exc) if exc is not None:
            return _is_validation_exception(exc)
        case _:
            return False


def _is_validation_exception(exc: ast.expr) -> bool:
    match exc:
        case ast.Name(id="ValueError") | ast.Call(func=ast.Name(id="ValueError")):
            return True
        case ast.Call(func=func, args=args, keywords=keywords) if _is_http_exception(func):
            return _has_validation_status_code(args, keywords)
        case _:
            return False


def _is_http_exception(func: ast.expr) -> bool:
    match func:
        case ast.Name(id="HTTPException") | ast.Attribute(attr="HTTPException"):
            return True
        case _:
            return False


def _has_validation_status_code(args: Sequence[ast.expr], keywords: Sequence[ast.keyword]) -> bool:
    status_expr: ast.expr | None = None
    for kw in keywords:
        if kw.arg == "status_code":
            status_expr = kw.value
            break
    if status_expr is None and args:
        status_expr = args[0]
    if status_expr is None:
        return False
    match status_expr:
        case ast.Constant(value=int() as code):
            return code in _VALIDATION_HTTP_CODES
        case ast.Attribute(attr=name) | ast.Name(id=name):
            return name in _VALIDATION_HTTP_NAMES
        case _:
            return False


def _enum_subset_comparison(
    test: ast.expr, typed_params: frozenset[str], contracts: DeclaredContracts
) -> _EnumSubsetCheck | None:
    match test:
        case ast.Compare(left=left, ops=[operator], comparators=[right]):
            pass
        case _:
            return None
    if not _is_boundary_target(left, typed_params):
        return None
    members = _compared_member_nodes(operator, right)
    if not members:
        return None
    resolved = [_resolve_enum_member(member, contracts) for member in members]
    if any(item is None for item in resolved):
        return None
    valid = [item for item in resolved if item is not None]
    enum_names = {item.enum_name for item in valid}
    if len(enum_names) != 1:
        return None
    unique_members = {item.member_name for item in valid}
    if len(unique_members) >= len(valid[0].all_members):
        return None
    spelled = ", ".join(f"`{ast.unparse(member)}`" for member in members)
    return _EnumSubsetCheck(ast.unparse(left), valid[0].enum_name, spelled)


def _is_boundary_target(node: ast.expr, typed_params: frozenset[str]) -> bool:
    match node:
        case ast.Name(id=name):
            return name in typed_params
        case ast.Attribute(value=ast.Name(id=name)):
            return name in typed_params
        case _:
            return False


def _compared_member_nodes(operator: ast.cmpop, right: ast.expr) -> list[ast.expr]:
    match operator, right:
        case (ast.Is() | ast.Eq() | ast.IsNot() | ast.NotEq(), _):
            return [right]
        case (ast.In() | ast.NotIn(), ast.Set(elts=elts) | ast.Tuple(elts=elts) | ast.List(elts=elts)) if elts:
            return elts
        case _:
            return []


def _resolve_enum_member(node: ast.expr, contracts: DeclaredContracts) -> _ResolvedMember | None:
    match node:
        case ast.Attribute(value=ast.Name() | ast.Attribute() as owner, attr=member):
            pass
        case _:
            return None
    declared = contracts.class_type(owner)
    if declared is None or len(declared.declaration.bases) != 1:
        return None
    base = stdlib_enum_base(declared.declaration.bases[0], contracts.imports_for(declared.unit))
    if base not in _ENUM_BASES:
        return None
    all_members = frozenset(class_enum_members(declared.declaration))
    if member not in all_members:
        return None
    return _ResolvedMember(declared.declaration.name, member, all_members)
