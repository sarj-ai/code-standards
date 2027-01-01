from __future__ import annotations

import ast
from pathlib import PurePosixPath
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override

from sarj_python_lint.rule_base import (
    AutofixPolicy,
    Diagnostic,
    ExampleOutcome,
    Rule,
    RuleCategory,
    RuleDocumentation,
    RuleExample,
    Severity,
)
from sarj_python_lint.rules._ast_index import walk
from sarj_python_lint.rules._ast_names import terminal_name
from sarj_python_lint.rules._model_scope import parse_annotation
from sarj_python_lint.rules._nonempty_guards import enclosing_function
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path
from sarj_python_lint.rules.prefer_typed_range_object import HTTP_ROUTE_METHODS, is_model_or_dataclass


if TYPE_CHECKING:
    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rule_base import DiagnosticSeverity


_TENANT_PARAM_NAMES: Final = frozenset({"organization_id", "tenant_id"})
_TENANT_COLLECTION_NAMES: Final = frozenset({"organization_ids", "tenant_ids"})
_TENANT_TYPE_SUFFIXES: Final = ("OrganizationId", "TenantId", "OrgId")
_OWNER_CLASS_SUFFIXES: Final = (
    "Store",
    "Repository",
    "Repo",
    "Service",
    "Reader",
    "Writer",
    "Dao",
    "Queries",
    "Sweep",
    "Sweeper",
)
_OWNER_FILE_SUFFIXES: Final = ("_store.py", "_repository.py", "_repo.py", "_service.py", "store.py", "service.py")
_FILTER_CLASS_SUFFIXES: Final = (
    "Filter",
    "Filters",
    "Query",
    "QueryParams",
    "Criteria",
    "Scope",
    "SweepInput",
    "ExportParams",
)
_FILTER_ACTION_PREFIXES: Final = ("List", "Search", "Find", "Query", "Count", "Export", "Delete", "Purge", "Sweep")
_FILTER_ACTION_SUFFIXES: Final = ("Input", "Request", "Params", "Filter", "Filters", "Query", "Options")
_EXEMPT_FUNCTION_PREFIXES: Final = ("to_", "from_", "parse_", "require_", "_require_")
_EXEMPT_FUNCTION_SUFFIXES: Final = ("_from_row", "_from_columns", "_to_row", "_to_model", "_from_model")
_VALIDATOR_DECORATORS: Final = frozenset({"model_validator", "field_validator", "root_validator"})
_FASTAPI_MARKERS: Final = frozenset({"Query", "Header", "Cookie", "Path", "Depends", "Security"})

_TENANT_COLLECTION: Final = re.compile(r"(?:^|_)(?:organization|tenant|org)_ids$")
_TENANT_CONDITION: Final = re.compile(
    r"(?P<excluded>\bNOT\s*\(?\s*)?(?:\b\w+\.)?\b(?:organization|tenant|org)_id\b[\"`]?(?:::\w+)?\s*(?:=|IN\b)",
    re.IGNORECASE,
)
_WHOLE_STATEMENT: Final = re.compile(r"\s*(?:SELECT|INSERT|UPDATE|DELETE|MERGE|WITH)\b", re.IGNORECASE)

_BAD_EXAMPLE: Final = """\
from typing import NewType

OrganizationId = NewType("OrganizationId", str)


class DocumentStore:
    def delete_many(self, organization_id: OrganizationId | None) -> int:
        return 0 if organization_id is None else 1
"""

_GOOD_EXAMPLE: Final = """\
from dataclasses import dataclass
from typing import NewType

OrganizationId = NewType("OrganizationId", str)


@dataclass(frozen=True, slots=True)
class SingleOrganizationScope:
    organization_id: OrganizationId


@dataclass(frozen=True, slots=True)
class AllOrganizationsScope:
    pass


type TenantScope = SingleOrganizationScope | AllOrganizationsScope


class DocumentStore:
    def delete_many(self, scope: TenantScope) -> int:
        match scope:
            case SingleOrganizationScope():
                return 1
            case AllOrganizationsScope():
                return 0
"""

_DROPPED_FILTER_EXAMPLE: Final = """\
def document_filters(organization_ids: list[str]) -> list[str]:
    conditions = ["deleted_at IS NULL"]
    if organization_ids:
        conditions.append("organization_id = ANY(%(organization_ids)s)")
    return conditions
"""

_KEPT_FILTER_EXAMPLE: Final = """\
def document_filters() -> list[str]:
    return ["deleted_at IS NULL", "organization_id = ANY(%(organization_ids)s)"]
"""


class _NullableScope(NamedTuple):
    type_name: str
    severity: DiagnosticSeverity


@final
class NoNullableTenantScope(Rule):
    id = "no-nullable-tenant-scope"
    code = "SARJ725"
    documentation = RuleDocumentation(
        default_level=Severity.ERROR,
        summary="Use an explicit tenant scope sum type instead of a nullable tenant identifier in stores and filters.",
        rationale=(
            "Accepting `organization_id: OrganizationId | None` or `tenant_id: TenantId | None` in a store, "
            "service, or query filter overloads `None` as 'all tenants', turning an accidental missing ID into a "
            "fail-open cross-tenant read or destructive sweep."
        ),
        remediation=(
            "Replace the nullable ID parameter or filter field with an explicit scope union such as "
            "`SingleOrganizationScope(organization_id) | AllOrganizationsScope`, and dispatch exhaustively "
            "with `match`. Where a query adds its tenant condition only for a non-empty list, add it for every list, so "
            "that an empty one finds nothing. If callers send an empty list to ask for everything, translate that "
            "once, where the request is read."
        ),
        category=RuleCategory.SECURITY,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Reports parameters named `organization_id` or `tenant_id` annotated with a nullable nominal ID type "
                "inside store, service, repository, reader, writer, or sweep classes and modules, as well as matching "
                "fields on query, filter, list, search, export, delete, or sweep input models."
            ),
            (
                "Reports `organization_ids` and `tenant_ids` in the same places as warnings when they are annotated "
                "with a nullable collection of nominal IDs. Any other name is reported when the collection holds an "
                "organization or tenant ID type."
            ),
            (
                "Exempts domain entity and row models where an unowned record legitimately has no tenant, pure row "
                "mappers, scope-requirement guards (`require_*`), synchronous `-> bool` feature/eligibility predicates, "
                "Pydantic validators, FastAPI HTTP boundary parameter adapters, and HTTP `*Request` DTOs defined in "
                "router modules."
            ),
            (
                "Also warns when a branch or conditional expression adds an `organization_id`, `tenant_id` or `org_id` "
                "condition only if a collection named like `organization_ids` is not empty. Silent when there is an "
                "`else` branch, when the branch runs a whole statement, or when the function also tests whether the "
                "same collection is empty, such as `if not ids: return`. Only conditions in string literals inside the "
                "branch are seen, not constants, helpers or query builders."
            ),
            "Tests, test-support modules, and generated files are excluded.",
        ),
        examples={
            "nullable-org-scope": RuleExample(
                title="Store method accepts nullable OrganizationId that fails open across tenants",
                outcome=ExampleOutcome.MATCH,
                files={"app/document_store.py": _BAD_EXAMPLE},
                focus_path="app/document_store.py",
                expected_count=1,
                public=True,
            ),
            "explicit-tenant-scope-union": RuleExample(
                title="Store method requires an explicit TenantScope sum type",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/document_store.py": _GOOD_EXAMPLE},
                focus_path="app/document_store.py",
                expected_count=0,
                public=True,
            ),
            "tenant-filter-dropped-for-empty-list": RuleExample(
                title="An empty list of organizations reads the documents of all of them",
                outcome=ExampleOutcome.MATCH,
                files={"app/document_filters.py": _DROPPED_FILTER_EXAMPLE},
                focus_path="app/document_filters.py",
                expected_count=1,
                public=True,
                scenario="empty-list",
            ),
            "tenant-filter-always-present": RuleExample(
                title="An empty list of organizations finds nothing",
                outcome=ExampleOutcome.NO_MATCH,
                files={"app/document_filters.py": _KEPT_FILTER_EXAMPLE},
                focus_path="app/document_filters.py",
                expected_count=0,
                public=True,
                scenario="empty-list",
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if (
            context.tree is None
            or context.generated
            or is_test_path(context.path)
            or is_test_support_path(context.path)
        ):
            return []
        posix_path = PurePosixPath(str(context.path))
        is_owner_file = posix_path.name.endswith(_OWNER_FILE_SUFFIXES)
        is_router_module = _is_router_module(posix_path, context)
        diagnostics: list[Diagnostic] = []
        for cls in context.nodes(ast.ClassDef):
            if _is_filter_model(cls, is_router_module=is_router_module):
                diagnostics.extend(_check_filter_class(cls, context, self.code))
        for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef):
            diagnostics.extend(_check_scope_function(fn, context, is_owner_file=is_owner_file, code=self.code))
        diagnostics.extend(_check_dropped_filters(context, self.code))
        return sorted(diagnostics, key=lambda item: (item.line, item.col))


def _check_filter_class(cls: ast.ClassDef, context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for stmt in cls.body:
        if not isinstance(stmt, ast.AnnAssign) or not isinstance(stmt.target, ast.Name):
            continue
        field_name = stmt.target.id
        if (
            (scope := _nullable_scope(field_name, stmt.annotation, context)) is None
            or context.suppressions.is_suppressed(stmt.lineno, code)
            or context.suppressions.is_suppressed(cls.lineno, code)
        ):
            continue
        message = (
            f"Filter model `{cls.name}` uses nullable tenant scope `{field_name}: {scope.type_name} | None`; "
            "replace it with an explicit scope sum type (e.g. `SingleOrganizationScope | AllOrganizationsScope`)."
        )
        diagnostics.append(Diagnostic(context.path, stmt.lineno, stmt.col_offset + 1, code, message, scope.severity))
    return diagnostics


def _check_scope_function(
    fn: ast.FunctionDef | ast.AsyncFunctionDef,
    context: PythonFileContext,
    *,
    is_owner_file: bool,
    code: str,
) -> list[Diagnostic]:
    if _is_exempt_function(fn):
        return []
    owner = context.parents.get(fn)
    in_owner_class = isinstance(owner, ast.ClassDef) and _is_owner_class(owner.name)
    in_module_owner = isinstance(owner, ast.Module) and is_owner_file
    if not (in_owner_class or in_module_owner):
        return []
    diagnostics: list[Diagnostic] = []
    for arg in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs):
        if arg.annotation is None or (scope := _nullable_scope(arg.arg, arg.annotation, context)) is None:
            continue
        if _has_fastapi_marker(arg.annotation):
            continue
        if context.suppressions.is_suppressed(fn.lineno, code) or context.suppressions.is_suppressed(arg.lineno, code):
            continue
        target_label = f"{owner.name}.{fn.name}" if isinstance(owner, ast.ClassDef) else fn.name
        message = (
            f"`{target_label}` accepts nullable tenant scope `{arg.arg}: {scope.type_name} | None`, which risks fail-open "
            "cross-tenant access; use an explicit scope sum type (e.g. `SingleOrganizationScope | AllOrganizationsScope`)."
        )
        diagnostics.append(Diagnostic(context.path, arg.lineno, arg.col_offset + 1, code, message, scope.severity))
    return diagnostics


def _check_dropped_filters(context: PythonFileContext, code: str) -> list[Diagnostic]:
    diagnostics: list[Diagnostic] = []
    for branch in context.nodes(ast.If, ast.IfExp):
        if (
            (tenants := _required_tenants(branch.test)) is None
            or not _adds_tenant_condition(branch)
            or _is_tested_elsewhere(tenants, branch, context)
            or context.suppressions.is_suppressed(branch.test.lineno, code)
        ):
            continue
        name = ast.unparse(tenants)
        message = (
            f"An empty `{name}` drops the tenant condition, so the query reads every tenant; add the condition for "
            "every list, and let only an explicit all-tenants scope leave it out."
        )
        diagnostics.append(
            Diagnostic(context.path, branch.test.lineno, branch.test.col_offset + 1, code, message, Severity.WARNING)
        )
    return diagnostics


def _required_tenants(test: ast.expr) -> ast.expr | None:
    match test:
        case ast.BoolOp(op=ast.And(), values=values):
            return next((found for value in values if (found := _required_tenants(value)) is not None), None)
        case ast.NamedExpr(value=value):
            return _required_tenants(value)
        case ast.Call(func=ast.Name(id="len" | "bool"), args=[argument]):
            return _required_tenants(argument)
        case (
            ast.Compare(
                left=ast.Call(func=ast.Name(id="len")) as size,
                ops=[ast.Gt() | ast.NotEq()],
                comparators=[ast.Constant(value=0)],
            )
            | ast.Compare(
                left=ast.Call(func=ast.Name(id="len")) as size, ops=[ast.GtE()], comparators=[ast.Constant(value=1)]
            )
        ):
            return _required_tenants(size)
        case ast.Name(id=name) | ast.Attribute(attr=name) if _TENANT_COLLECTION.search(name):
            return test
        case _:
            return None


def _adds_tenant_condition(branch: ast.If | ast.IfExp) -> bool:
    match branch:
        case ast.If(body=body, orelse=[]):
            return any(_has_tenant_condition(statement) for statement in body)
        case ast.IfExp(
            body=body, orelse=ast.Constant(value="" | None) | ast.JoinedStr(values=[]) | ast.TemplateStr(values=[])
        ):
            return _has_tenant_condition(body)
        case _:
            return False


def _has_tenant_condition(node: ast.AST) -> bool:
    texts = [part.value for part in walk(node) if isinstance(part, ast.Constant) and isinstance(part.value, str)]
    return not any(_WHOLE_STATEMENT.match(text) for text in texts) and any(
        match["excluded"] is None for text in texts for match in _TENANT_CONDITION.finditer(text)
    )


def _is_tested_elsewhere(tenants: ast.expr, branch: ast.If | ast.IfExp, context: PythonFileContext) -> bool:
    if (function := enclosing_function(branch, context)) is None:
        return False
    own_parts = set(walk(branch.test))
    target = ast.dump(tenants)
    return any(
        node not in own_parts and (tested := _tested_operand(node)) is not None and ast.dump(tested) == target
        for node in walk(function)
    )


def _tested_operand(node: ast.AST) -> ast.expr | None:
    match node:
        case (
            ast.UnaryOp(op=ast.Not(), operand=ast.Call(func=ast.Name(id="len" | "bool"), args=[tested]))
            | ast.UnaryOp(op=ast.Not(), operand=tested)
            | ast.Assert(test=tested)
            | ast.Compare(
                left=ast.Call(func=ast.Name(id="len"), args=[tested]), comparators=[ast.Constant(value=0 | 1)]
            )
            | ast.Compare(left=tested, comparators=[ast.List(elts=[]) | ast.Tuple(elts=[])])
        ):
            return tested
        case _:
            return None


def _is_owner_class(name: str) -> bool:
    return name.removesuffix("Impl").endswith(_OWNER_CLASS_SUFFIXES)


def _is_router_module(path: PurePosixPath, context: PythonFileContext) -> bool:
    if path.name.endswith("_router.py") or "routers" in path.parts:
        return True
    return any(_is_http_route_handler(fn) for fn in context.nodes(ast.FunctionDef, ast.AsyncFunctionDef))


def _is_filter_model(cls: ast.ClassDef, *, is_router_module: bool) -> bool:
    if not is_model_or_dataclass(cls):
        return False
    name = cls.name.lstrip("_")
    if "Webhook" in name or (is_router_module and name.endswith("Request")):
        return False
    return name.endswith(_FILTER_CLASS_SUFFIXES) or (
        name.startswith(_FILTER_ACTION_PREFIXES) and name.endswith(_FILTER_ACTION_SUFFIXES)
    )


def _is_http_route_handler(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in HTTP_ROUTE_METHODS
        for decorator in fn.decorator_list
    )


def _is_exempt_function(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    if (
        (fn.name.startswith("__") and fn.name.endswith("__"))
        or fn.name.startswith(_EXEMPT_FUNCTION_PREFIXES)
        or fn.name.endswith(_EXEMPT_FUNCTION_SUFFIXES)
        or _is_sync_bool_predicate(fn)
    ):
        return True
    for decorator in fn.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if terminal_name(target) in _VALIDATOR_DECORATORS:
            return True
    return _is_http_route_handler(fn)


def _is_sync_bool_predicate(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return (
        isinstance(fn, ast.FunctionDef)
        and fn.returns is not None
        and terminal_name(_unwrap_annotated(fn.returns)) == "bool"
    )


def _has_fastapi_marker(annotation: ast.expr) -> bool:
    if (parsed := parse_annotation(annotation)) is None:
        return False
    stack: list[ast.expr] = [parsed]
    while stack:
        current = stack.pop()
        if _annotated_has_marker(current):
            return True
        stack.extend(_child_annotations(current))
    return False


def _annotated_has_marker(node: ast.expr) -> bool:
    if (
        not isinstance(node, ast.Subscript)
        or terminal_name(node.value) != "Annotated"
        or not isinstance(node.slice, ast.Tuple)
    ):
        return False
    return any(_is_fastapi_marker_expr(meta) for meta in node.slice.elts[1:])


def _child_annotations(node: ast.expr) -> list[ast.expr]:
    if (
        isinstance(node, ast.Subscript)
        and terminal_name(node.value) == "Annotated"
        and isinstance(node.slice, ast.Tuple)
        and node.slice.elts
    ):
        inner = parse_annotation(node.slice.elts[0])
        return [] if inner is None else [inner]
    if (members := _union_members(node)) is not None:
        return [inner for member in members if (inner := parse_annotation(member)) is not None]
    return []


def _is_fastapi_marker_expr(meta: ast.expr) -> bool:
    target = meta.func if isinstance(meta, ast.Call) else meta
    return terminal_name(target) in _FASTAPI_MARKERS


def _nullable_scope(name: str, annotation: ast.expr, context: PythonFileContext) -> _NullableScope | None:
    if name in _TENANT_PARAM_NAMES:
        if (member := _nullable_member(annotation)) is None or (nominal := _nominal_id_name(member, context)) is None:
            return None
        return _NullableScope(nominal, Severity.ERROR)
    if (
        not isinstance(member := _nullable_member(annotation), ast.Subscript)
        or (container := terminal_name(member.value)) is None
    ):
        return None
    element = member.slice
    if isinstance(element, ast.Tuple):
        if container.lower() != "tuple" or not element.elts:
            return None
        element = element.elts[0]
    if (
        (parsed := parse_annotation(element)) is None
        or (nominal := _nominal_id_name(_unwrap_annotated(parsed), context)) is None
        or (name not in _TENANT_COLLECTION_NAMES and not nominal.endswith(_TENANT_TYPE_SUFFIXES))
    ):
        return None
    return _NullableScope(f"{container}[{nominal}]", Severity.WARNING)


def _nullable_member(annotation: ast.expr) -> ast.expr | None:
    if (parsed := parse_annotation(annotation)) is None or (
        members := _union_members(_unwrap_annotated(parsed))
    ) is None:
        return None
    has_none = any(isinstance(member, ast.Constant) and member.value is None for member in members)
    if not has_none:
        return None
    non_none = [member for member in members if not (isinstance(member, ast.Constant) and member.value is None)]
    if len(non_none) != 1 or (inner := parse_annotation(non_none[0])) is None:
        return None
    return _unwrap_annotated(inner)


def _nominal_id_name(core: ast.expr, context: PythonFileContext) -> str | None:
    resolved = context.module_imports.resolved_qualified_name(core)
    name = resolved.rsplit(".", 1)[-1] if resolved is not None else terminal_name(core)
    if name is None or not _is_nominal_tenant_id(name):
        return None
    return name


def _is_nominal_tenant_id(name: str) -> bool:
    if name in {"str", "int", "UUID", "Any", "object"}:
        return False
    return name.endswith("Id") or "OrganizationId" in name or "TenantId" in name or "OrgId" in name


def _unwrap_annotated(annotation: ast.expr) -> ast.expr:
    current = annotation
    while isinstance(current, ast.Subscript) and terminal_name(current.value) == "Annotated":
        current = (
            current.slice.elts[0] if isinstance(current.slice, ast.Tuple) and current.slice.elts else current.slice
        )
    return current


def _union_members(node: ast.expr) -> list[ast.expr] | None:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        members: list[ast.expr] = []
        stack: list[ast.expr] = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, ast.BinOp) and isinstance(current.op, ast.BitOr):
                stack.extend((current.right, current.left))
            else:
                members.append(current)
        return members
    if isinstance(node, ast.Subscript):
        wrapper = terminal_name(node.value)
        if wrapper == "Optional":
            return [node.slice, ast.Constant(value=None)]
        if wrapper == "Union" and isinstance(node.slice, ast.Tuple):
            return list(node.slice.elts)
    return None
