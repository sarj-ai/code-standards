import ast
import builtins
from collections import defaultdict
import copy
from itertools import pairwise
import re
from typing import TYPE_CHECKING, Final, NamedTuple, final, override
from weakref import WeakKeyDictionary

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
from sarj_python_lint.rules._ast_index import parent_map, statement_blocks, walk as walk_ast
from sarj_python_lint.rules._ast_names import assigned_names, enclosing_scope, parameters_with_defaults, self_field
from sarj_python_lint.rules._fastapi import HTTP_METHODS, route_path
from sarj_python_lint.rules._guard_factories import hand_written_guards
from sarj_python_lint.rules._imports import ImportIndex
from sarj_python_lint.rules._paths import is_test_path, is_test_support_path


if TYPE_CHECKING:
    from collections.abc import Collection, Iterator, Mapping, Sequence
    from pathlib import Path

    from sarj_python_lint._file_context import PythonFileContext
    from sarj_python_lint.rules._domain_boundaries import Function
    from sarj_python_lint.rules._project_index import ProjectIndexSet, SourceUnit


_FUNCTIONS: Final = (ast.FunctionDef, ast.AsyncFunctionDef)
_BUILTINS: Final = frozenset(dir(builtins))
_OPAQUE: Final = (
    *_FUNCTIONS,
    ast.ClassDef,
    ast.Global,
    ast.Import,
    ast.ImportFrom,
    ast.Lambda,
    ast.Nonlocal,
    ast.Yield,
    ast.YieldFrom,
)
_MARKERS: Final = ("Depends", "Security")
_FASTAPI: Final = frozenset({"fastapi", "fastapi.param_functions"})
_ROUTER_SOURCES: Final = frozenset({"fastapi", "fastapi.routing"})
_MARKER: Final = re.compile(r"\b(?:APIRouter|Depends|Security)\s*\(")
_MARKER_BYTES: Final = re.compile(rb"\b(?:APIRouter|Depends|Security)\s*\(")
_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/flags.py": "class Flag:\n    def on(self) -> bool: ...\n",
    "app/tenant.py": "def current_tenant() -> str: ...\n",
    "app/routers/__init__.py": '"""Routers."""\n',
}
_ROUTER: Final = (
    "from fastapi import APIRouter, Depends, HTTPException\n\n"
    "from app.flags import Flag\nfrom app.tenant import current_tenant\n\n\n"
    "class {name}Router:\n    def __init__(self, enabled: Flag) -> None:\n        self.enabled = enabled\n\n"
    "    async def _require_enabled(self) -> None:\n        if not self.enabled.on(current_tenant()):\n"
    "            raise HTTPException(404, '{name} are off')\n\n"
    "    def build(self) -> APIRouter:\n"
    "        return APIRouter(prefix='/{name}', dependencies=[Depends(self._require_enabled)])\n"
)
_SHARED: Final = (
    "from fastapi import APIRouter, Depends\n\nfrom app.flags import Flag, require_flag\n\n\n"
    "class RefundsRouter:\n    def __init__(self, enabled: Flag) -> None:\n        self.enabled = enabled\n\n"
    "    def build(self) -> APIRouter:\n"
    "        guard = require_flag(self.enabled, detail='Refunds are off')\n"
    "        return APIRouter(prefix='/refunds', dependencies=[Depends(guard)])\n"
)
_LOOKUP_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/orders.py": (
        "class Missing: ...\n\n\nclass OrderStore:\n    async def find(self, order_id: str) -> str | Missing: ...\n"
    ),
    "app/routers/__init__.py": '"""Routers."""\n',
}
_LOOKUP_ROUTER: Final = (
    "from fastapi import APIRouter, HTTPException\n\nfrom app.orders import Missing, OrderStore\n\n\n"
    "class {name}Router:\n    def __init__(self, orders: OrderStore) -> None:\n        self.orders = orders\n\n"
    "    def build(self) -> APIRouter:\n        router = APIRouter()\n\n"
    "        @router.get('/orders/{{order_id}}/{name}')\n"
    "        async def read(order_id: str) -> str:\n            return await self._order(order_id)\n\n"
    "        return router\n\n"
    "    async def _order(self, order_id: str) -> str:\n"
    "        match await self.orders.find(order_id):\n"
    "            case Missing():\n                raise HTTPException(404, 'No order for {name}')\n"
    "            case order:\n                return order\n"
)
_FOCUS: Final = "app/routers/refunds.py"
_ALLOWED_ROUTE_COPIES: Final = 2
_ANNOTATED: Final = frozenset({"typing.Annotated", "typing_extensions.Annotated"})
_READ: Final = "order = await self.orders.find(order_id)\n            if order is None:\n                raise Missing"
_ROUTES: Final = (
    "from fastapi import APIRouter\n\nfrom app.orders import Missing, OrderStore\n\n\n"
    "class OrderRouter:\n    def __init__(self, orders: OrderStore) -> None:\n        self.orders = orders\n\n"
    "    def build(self) -> APIRouter:\n        router = APIRouter(prefix='/orders/{{order_id}}')\n\n"
    "        @router.get('')\n        async def show(order_id: str) -> str:\n"
    "            {read}\n            return order\n\n"
    "        @router.get('/lines')\n        async def lines(order_id: str) -> str:\n"
    "            {read}\n            return order.lines\n\n"
    "        @router.delete('')\n        async def cancel(order_id: str) -> None:\n"
    "            {read}\n            await self.orders.cancel(order)\n\n"
    "        return router\n\n"
    "    async def _order(self, order_id: str) -> str:\n"
    "        if (order := await self.orders.find(order_id)) is None:\n            raise Missing\n"
    "        return order\n"
)
_CALLER_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/accounts.py": (
        "from fastapi import HTTPException, Request\n\n\n"
        "def account_of(request: Request) -> str | None: ...\n\n\n"
        "def require_account(request: Request) -> str:\n    if (account := account_of(request)) is None:\n"
        "        raise HTTPException(400, 'No account')\n    return account\n"
    ),
    "app/routers/__init__.py": '"""Routers."""\n',
}
_CALLER: Final = (
    "account = account_of(request)\n    if account is None:\n        raise HTTPException(400, 'An account is required')"
)
_SHARED_CALLER: Final = "account = require_account(request)"
_CALLER_ROUTES: Final = (
    "from fastapi import APIRouter, HTTPException, Request\n\nfrom app.accounts import account_of, require_account\n\n\n"
    "router = APIRouter()\n\n\n"
    "@router.get('/{first}')\ndef {first}(request: Request) -> str:\n    {read}\n    return account\n\n\n"
    "@router.get('/{second}')\ndef {second}(request: Request) -> str:\n    {read}\n    return account\n"
)
_SCOPE_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/scope.py": (
        "from fastapi import HTTPException\n\n\n"
        "class Scope:\n    def allows(self, account: str) -> bool: ...\n\n\n"
        "def require_account(scope: Scope, account: str) -> None:\n    if not scope.allows(account):\n"
        "        raise HTTPException(403, 'Not your account')\n"
    ),
    "app/routers/__init__.py": '"""Routers."""\n',
}
_SCOPE_CHECK: Final = "if not scope.allows(account):\n        raise HTTPException(403, 'Not your account')"
_SCOPE_ROUTES: Final = (
    "from typing import Annotated\n\nfrom fastapi import APIRouter, HTTPException, Path, Security\n\n"
    "from app.scope import Scope, require_account\n\n\nrouter = APIRouter(prefix='/accounts/{{account}}')\n\n\n"
    "@router.get('')\ndef show(account: Annotated[str, Path()], scope: Annotated[Scope, Security(Scope)]) -> str:\n"
    "    {check}\n    return account\n\n\n"
    "@router.get('/refunds')\ndef refunds(account: str, scope: Annotated[Scope, Security(Scope)]) -> str:\n"
    "    {check}\n    return account\n\n\n"
    "@router.delete('')\ndef close(account: str, scope: Annotated[Scope, Security(Scope)]) -> None:\n    {check}\n"
)
_STAFF_BASE: Final[Mapping[str, str]] = {
    "app/__init__.py": '"""Application."""\n',
    "app/access.py": (
        "from collections.abc import Callable\n\nfrom fastapi import HTTPException, Request\n\n\n"
        "class Staff: ...\n\n\nclass Customer: ...\n\n\n"
        "def caller_of(request: Request) -> Staff | Customer: ...\n\n\n"
        "def require_staff(*, detail: str) -> Callable[[Request], Staff]:\n"
        "    def dependency(request: Request) -> Staff:\n        caller = caller_of(request)\n"
        "        if not isinstance(caller, Staff):\n            raise HTTPException(403, detail)\n"
        "        return caller\n\n    return dependency\n"
    ),
    "app/routers/__init__.py": '"""Routers."""\n',
}
_STAFF_ROUTE_WRITTEN_OUT: Final = (
    "from typing import Annotated\n\nfrom fastapi import APIRouter, Depends, HTTPException\n\n"
    "from app.access import Customer, Staff, caller_of\n\n\nrouter = APIRouter()\n\n\n"
    "@router.post('/refunds')\n"
    "def refund(caller: Annotated[Staff | Customer, Depends(caller_of)]) -> None:\n"
    "    if not isinstance(caller, Staff):\n        raise HTTPException(403, 'Only staff can refund')\n"
    "    pay_back(caller)\n"
)
_STAFF_ROUTE: Final = (
    "from typing import Annotated\n\nfrom fastapi import APIRouter, Depends\n\n"
    "from app.access import Staff, require_staff\n\n\nrouter = APIRouter()\n"
    "refunding_staff = require_staff(detail='Only staff can refund')\n\n\n"
    "@router.post('/refunds')\ndef refund(caller: Annotated[Staff, Depends(refunding_staff)]) -> None:\n"
    "    pay_back(caller)\n"
)


class _Guard(NamedTuple):
    path: Path
    function: Function
    check: str
    injected: bool


class _NotComparableError(Exception):
    pass


class _Read(NamedTuple):
    name: str
    value: ast.expr
    condition: ast.expr
    statement: ast.stmt


class _RouteRead(NamedTuple):
    route: Function
    statement: ast.stmt


class _Refusal(NamedTuple):
    path: Path
    function: str
    line: int
    column: int
    check: str
    reads: bool = True
    in_route: bool = True


class _WrittenOut(NamedTuple):
    lines: Sequence[int]
    finding: Diagnostic


class _Copied[T](NamedTuple):
    item: T
    copies: Sequence[T]


class _ProjectCopies(NamedTuple):
    guards: Mapping[Path, Sequence[_Copied[_Guard]]]
    refusals: Mapping[Path, Sequence[_Copied[_Refusal]]]


_PROJECT_COPIES: WeakKeyDictionary[ProjectIndexSet, _ProjectCopies] = WeakKeyDictionary()


@final
class NoCopiedRouteGuard(ProjectRule):
    id = "no-copied-route-guard"
    code = "SARJ836"
    documentation = RuleDocumentation(
        default_level=Severity.WARNING,
        summary="Write an access check that several routers or routes share once.",
        rationale=(
            "Each new router that brings its own copy of an access check adds a place to change when the check does. "
            "A copy that is missed lets requests through that the other routers refuse, and nothing fails. The same holds "
            "for routes of one router that each read the record and check who may see it. A check that is written out "
            "although a function already builds it as a dependency is the same copy."
        ),
        remediation=(
            "When the finding names a function that builds the check, use what it returns as the dependency. Otherwise "
            "write one function that takes what differs, such as the flag and the error, and returns the dependency. "
            "Pass its result to Depends in each router and delete the copies. For a lookup that routes call "
            "themselves, write one function that takes the store and the errors, and call it from each router. Within "
            "one router, a private method that returns the record is enough."
        ),
        category=RuleCategory.ARCHITECTURE,
        autofix=AutofixPolicy.NONE,
        limitations=(
            (
                "Only undecorated functions that raise and use an imported name outside the raise are compared: module-level "
                "functions and methods that the module passes to FastAPI's Depends or Security by name, and methods "
                "that a class which creates an APIRouter calls as self.method()."
            ),
            (
                "Everything but the raised error must be equal. Parameters of an injected check keep their names, "
                "annotations and defaults, because FastAPI reads the request from them. Parameters of a method that "
                "is only called may have other names and annotations. Local variables may have other names, and "
                "async def equals def."
            ),
            (
                "Names are compared by the import they come from, and attributes of self by the annotation of the "
                "constructor parameter or class field that sets them. A check that uses another name of its own "
                "module, another method or an attribute without such an annotation is not compared."
            ),
            (
                "Copied functions in one module, in tests, in generated files and in packages that nothing links are not "
                "reported. Module-level copies of three or more statements that also raise the same error are "
                "reported by SARJ760 too."
            ),
            (
                "Within one class, or among the module-level routes of one file, the third and each later route is "
                "reported when it awaits a value and refuses on the same first condition as two routes before it: "
                "an assignment followed by an `if` that ends in `raise`, or both in one `if`. The awaited expression "
                "and the condition must be equal apart from the name of the value. The error may differ."
            ),
            (
                "Routes of any linked modules are each reported when three or more read a value with an imported "
                "function, without await, and refuse on the same condition in the next statement. Such a read may use "
                "only imported names and route parameters of the same name and type. A read of an attribute of "
                "self, or one with a statement before the refusal, is not compared."
            ),
            (
                "A route is also reported when an `if` that only raises has the same condition and the same error as in "
                "two other functions of linked modules that use APIRouter, Depends or Security. The condition must use a "
                "parameter and the error an imported name. Apart from those, only built-ins are allowed, and parameters "
                "must have the same name and type. Functions that are not routes count as copies but are not reported."
            ),
            (
                "One copy is enough when a public function builds the same check: it takes the error detail as its only "
                "required parameter, of type str, and returns a function of the request that reads one value with one "
                "function, raises HTTPException on a condition and returns nothing or that value. A function that starts "
                "with the same read, condition and status is reported, also when a route parameter gets the value from "
                "Depends. Its detail must be a string, or a name or attribute from module level. A check that comes later "
                "in the function, raises through a helper or sends another status or headers is not reported."
            ),
        ),
        examples={
            "copied-flag-check": RuleExample(
                title="Two routers carry the same flag check",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_BASE,
                    "app/routers/invoices.py": _ROUTER.format(name="Invoices"),
                    _FOCUS: _ROUTER.format(name="Refunds"),
                },
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
            ),
            "copied-lookup": RuleExample(
                title="Two routers find a record or refuse in the same way",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_LOOKUP_BASE,
                    "app/routers/invoices.py": _LOOKUP_ROUTER.format(name="invoices"),
                    _FOCUS: _LOOKUP_ROUTER.format(name="refunds"),
                },
                focus_path=_FOCUS,
                expected_count=1,
            ),
            "copied-route-read": RuleExample(
                title="Three routes of one router each read the order and refuse when it is missing",
                outcome=ExampleOutcome.MATCH,
                files={**_LOOKUP_BASE, _FOCUS: _ROUTES.format(read=_READ)},
                focus_path=_FOCUS,
                expected_count=1,
            ),
            "shared-route-read": RuleExample(
                title="The routes call one method that reads the order or refuses",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_LOOKUP_BASE, _FOCUS: _ROUTES.format(read="order = await self._order(order_id)")},
                focus_path=_FOCUS,
                expected_count=0,
            ),
            "copied-caller-refusal": RuleExample(
                title="Routes of two modules each look up the caller's account and refuse when there is none",
                outcome=ExampleOutcome.MATCH,
                files={
                    **_CALLER_BASE,
                    "app/routers/invoices.py": _CALLER_ROUTES.format(first="invoices", second="credits", read=_CALLER),
                    _FOCUS: _CALLER_ROUTES.format(first="refunds", second="disputes", read=_CALLER),
                },
                focus_path=_FOCUS,
                expected_count=2,
            ),
            "shared-caller-refusal": RuleExample(
                title="One function returns the caller's account or refuses",
                outcome=ExampleOutcome.NO_MATCH,
                files={
                    **_CALLER_BASE,
                    "app/routers/invoices.py": _CALLER_ROUTES.format(
                        first="invoices", second="credits", read=_SHARED_CALLER
                    ),
                    _FOCUS: _CALLER_ROUTES.format(first="refunds", second="disputes", read=_SHARED_CALLER),
                },
                focus_path=_FOCUS,
                expected_count=0,
            ),
            "copied-parameter-refusal": RuleExample(
                title="Three routes refuse on the same condition with the same error",
                outcome=ExampleOutcome.MATCH,
                files={**_SCOPE_BASE, _FOCUS: _SCOPE_ROUTES.format(check=_SCOPE_CHECK)},
                focus_path=_FOCUS,
                expected_count=3,
            ),
            "shared-parameter-refusal": RuleExample(
                title="The routes call one function that refuses",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_SCOPE_BASE, _FOCUS: _SCOPE_ROUTES.format(check="require_account(scope, account)")},
                focus_path=_FOCUS,
                expected_count=0,
            ),
            "written-out-dependency": RuleExample(
                title="The route writes out the check that a shared function builds",
                outcome=ExampleOutcome.MATCH,
                files={**_STAFF_BASE, _FOCUS: _STAFF_ROUTE_WRITTEN_OUT},
                focus_path=_FOCUS,
                expected_count=1,
                public=True,
                scenario="existing-dependency",
            ),
            "used-dependency": RuleExample(
                title="The route uses the dependency that the shared function builds",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_STAFF_BASE, _FOCUS: _STAFF_ROUTE},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
                scenario="existing-dependency",
            ),
            "shared-flag-check": RuleExample(
                title="One function makes the check for each router",
                outcome=ExampleOutcome.NO_MATCH,
                files={**_BASE, "app/routers/invoices.py": _ROUTER.format(name="Invoices"), _FOCUS: _SHARED},
                focus_path=_FOCUS,
                expected_count=0,
                public=True,
            ),
        },
    )
    description = documentation.summary

    @override
    def check_context(self, context: PythonFileContext) -> list[Diagnostic]:
        if context.generated or _for_tests(context.path):
            return []
        written_out = list(self._written_out(context))
        lines = {line for item in written_out for line in item.lines}
        copies = [
            *self._copied_reads(context),
            *self._copied_functions(context),
            *self._copied_refusals(context),
        ]
        return [*(item.finding for item in written_out), *(finding for finding in copies if finding.line not in lines)]

    def _written_out(self, context: PythonFileContext) -> Iterator[_WrittenOut]:
        project = self.project_indexes
        if (
            project is None
            or context.tree is None
            or _MARKER.search(context.source) is None
            or (unit := project.unit(context.path)) is None
        ):
            return
        for guard in hand_written_guards(project, unit, context.tree):
            lines = (guard.function.lineno, guard.statement.lineno)
            factory = next(
                (item for item in guard.factories if _linked(context, project, unit.path, item.unit.path)), None
            )
            if factory is None or any(context.suppressions.is_suppressed(line, self.code) for line in lines):
                continue
            yield _WrittenOut(
                lines,
                Diagnostic(
                    context.path,
                    guard.statement.lineno,
                    guard.statement.col_offset + 1,
                    self.code,
                    f"`{guard.function.name}` writes out the check that `{factory.name}({factory.error}=...)` in "
                    f"`{factory.unit.module}` makes; use what that returns as the dependency.",
                    severity=Severity.WARNING,
                ),
            )

    def _copied_reads(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        for first, second, *copies in _same_reads(context):
            for route, statement in copies:
                if context.suppressions.is_suppressed(statement.lineno, self.code):
                    continue
                yield Diagnostic(
                    context.path,
                    statement.lineno,
                    statement.col_offset + 1,
                    self.code,
                    f"`{route.name}` reads and refuses with the same code as `{first.route.name}` and "
                    f"`{second.route.name}`; move that code to one function that returns what was read.",
                    severity=Severity.WARNING,
                )

    def _copied_functions(self, context: PythonFileContext) -> list[Diagnostic]:
        project = self.project_indexes
        if project is None or _MARKER.search(context.source) is None or (unit := project.unit(context.path)) is None:
            return []
        findings: list[Diagnostic] = []
        for guard, copies in _copies_if_any_in(unit, context.tree, project).guards.get(unit.path, ()):
            line = guard.function.lineno
            original = next(
                (
                    other
                    for other in _same_use_first(guard, copies)
                    if other.path != guard.path and _linked(context, project, guard.path, other.path)
                ),
                None,
            )
            if original is None or context.suppressions.is_suppressed(line, self.code):
                continue
            findings.append(
                Diagnostic(
                    context.path,
                    line,
                    guard.function.col_offset + 1,
                    self.code,
                    f"`{guard.function.name}` makes the same check as `{original.function.name}` in "
                    f"`{original.path.name}`; share one {'dependency' if guard.injected else 'function'} "
                    "that takes the error to raise.",
                    severity=Severity.WARNING,
                )
            )
        return findings

    def _copied_refusals(self, context: PythonFileContext) -> Iterator[Diagnostic]:
        project = self.project_indexes
        if project is None or _MARKER.search(context.source) is None or (unit := project.unit(context.path)) is None:
            return
        for refusal, copies in _copies_if_any_in(unit, context.tree, project).refusals.get(unit.path, ()):
            others = [
                other
                for other in copies
                if other is not refusal
                and (other.path == refusal.path or _linked(context, project, refusal.path, other.path))
            ]
            if (
                not refusal.in_route
                or len(others) < _ALLOWED_ROUTE_COPIES
                or context.suppressions.is_suppressed(refusal.line, self.code)
            ):
                continue
            first, second = (f"`{other.function}` in `{other.path.name}`" for other in others[:_ALLOWED_ROUTE_COPIES])
            same = (
                f"reads and refuses with the same code as {first} and {second}; "
                "call one function that returns the value or raises."
                if refusal.reads
                else f"refuses on the same condition and with the same error as {first} and {second}; "
                "call one function that makes this check."
            )
            yield Diagnostic(
                context.path,
                refusal.line,
                refusal.column + 1,
                self.code,
                f"`{refusal.function}` {same}",
                severity=Severity.WARNING,
            )


def _for_tests(path: Path) -> bool:
    return is_test_path(path) or is_test_support_path(path)


def _same_reads(context: PythonFileContext) -> Iterator[Sequence[_RouteRead]]:
    if (
        context.tree is None
        or "fastapi" not in context.source
        or context.source.count("raise ") <= _ALLOWED_ROUTE_COPIES
    ):
        return
    parents = parent_map(context.tree)
    groups: dict[ast.AST | None, dict[str, list[_RouteRead]]] = defaultdict(lambda: defaultdict(list))
    for route in sorted(context.nodes(*_FUNCTIONS), key=lambda function: function.lineno):
        if not route.decorator_list or not context.fastapi.routes(route):
            continue
        reads = groups[enclosing_scope(parents, route, (ast.ClassDef,))]
        awaited = [(_shape(read), read.statement) for read in _refused_reads(route) if _awaits(read.value)]
        for shape, statement in dict(reversed(awaited)).items():
            reads[shape].append(_RouteRead(route, statement))
    for reads in groups.values():
        yield from (copies for copies in reads.values() if len(copies) > _ALLOWED_ROUTE_COPIES)


def _refused_reads(route: Function) -> Iterator[_Read]:
    for block in statement_blocks(route.body):
        for statement, following in pairwise([*block, ast.Pass()]):
            match statement:
                case (
                    ast.Assign(targets=[ast.Name(id=name)], value=value)
                    | ast.AnnAssign(target=ast.Name(id=name), value=ast.expr() as value)
                ) if (refusal := _refusal(following)) is not None:
                    yield _Read(name, value, refusal, statement)
                case ast.If(test=test) if _refusal(statement) is not None and (named := _only_named(test)):
                    yield _Read(named.target.id, named.value, test, statement)
                case _:
                    pass


def _shape(read: _Read) -> str:
    condition = ast.dump(read.condition)
    if (named := _only_named(read.condition)) is not None and named.target.id == read.name:
        condition = condition.replace(ast.dump(named), ast.dump(ast.Name(read.name, ast.Load())))
    return f"{ast.dump(read.value)} {condition}".replace(f"Name(id={read.name!r}", "Name(id=''")


def _refusal(statement: ast.stmt) -> ast.expr | None:
    match statement:
        case ast.If(test=test, body=[*_, ast.Raise()], orelse=[]):
            return test
        case _:
            return None


def _only_named(test: ast.expr) -> ast.NamedExpr | None:
    named = [node for node in walk_ast(test) if isinstance(node, ast.NamedExpr)]
    return named[0] if len(named) == 1 else None


def _awaits(value: ast.expr) -> bool:
    return any(isinstance(node, ast.Await) for node in walk_ast(value))


def _same_use_first(guard: _Guard, copies: Sequence[_Guard]) -> Sequence[_Guard]:
    return sorted(copies, key=lambda other: other.injected != guard.injected)


def _linked(context: PythonFileContext, project: ProjectIndexSet, path: Path, other: Path) -> bool:
    session = context.session
    return not session.nominal_project.proves_unlinked(path, other, session.first_party, project)


def _copies_if_any_in(unit: SourceUnit, tree: ast.Module | None, project: ProjectIndexSet) -> _ProjectCopies:
    if (cached := _PROJECT_COPIES.get(project)) is not None:
        return cached
    if tree is None:
        return _ProjectCopies({}, {})
    module = _ModuleReader(unit, tree)
    if not any(module.read()) and not any(refusal.in_route for refusal in module.refusals()):
        return _ProjectCopies({}, {})
    return _project_copies(project)


def _project_copies(project: ProjectIndexSet) -> _ProjectCopies:
    guards: list[_Guard] = []
    refusals: list[_Refusal] = []
    for unit in project.source_units:
        if (
            _for_tests(unit.path)
            or not project.unit_may_match_regex(unit, _MARKER_BYTES, _MARKER)
            or project.is_generated_unit(unit)
            or (tree := unit.tree_without_keeping_it()) is None
        ):
            continue
        module = _ModuleReader(unit, tree)
        guards.extend(module.read())
        refusals.extend(module.refusals())
    copies = _ProjectCopies(
        _by_path(sorted(guards, key=lambda item: (str(item.path), item.function.lineno))),
        _by_path(sorted(refusals, key=lambda item: (str(item.path), item.line))),
    )
    _PROJECT_COPIES[project] = copies
    return copies


def _by_path[T: (_Guard, _Refusal)](items: Sequence[T]) -> Mapping[Path, Sequence[_Copied[T]]]:
    same: dict[str, list[T]] = defaultdict(list)
    for item in items:
        same[item.check].append(item)
    copied: dict[Path, list[_Copied[T]]] = defaultdict(list)
    for copies in same.values():
        for item in copies:
            copied[item.path].append(_Copied(item, copies))
    return copied


class _ModuleReader:
    def __init__(self, unit: SourceUnit, tree: ast.Module) -> None:
        self._unit = unit
        self._tree = tree
        self._own_names = frozenset(_own_names(tree))
        self._imports = ImportIndex.from_tree(tree, module_scope_only=True)

    def read(self) -> Iterator[_Guard]:
        functions = {node.id for node in self._injected(self._tree) if isinstance(node, ast.Name)}
        for statement in self._tree.body:
            match statement:
                case ast.FunctionDef() | ast.AsyncFunctionDef():
                    yield from self._guards([statement], functions, None)
                case ast.ClassDef(body=body):
                    methods = {name for node in self._injected(statement) if (name := self_field(node)) is not None}
                    yield from self._guards(body, methods, statement)
                    yield from self._guards(body, self._called(statement) - methods, statement, injected=False)
                case _:
                    pass

    def refusals(self) -> Iterator[_Refusal]:
        for function in walk_ast(self._tree):
            if not isinstance(function, _FUNCTIONS):
                continue
            in_route = any(_is_route_decorator(item) for item in function.decorator_list)
            yield from self._parameter_refusals(function, in_route=in_route)
            if in_route:
                yield from self._read_refusals(function)

    def _parameter_refusals(self, function: Function, *, in_route: bool) -> Iterator[_Refusal]:
        seen: set[str] = set()
        for statement in (statement for block in statement_blocks(function.body) for statement in block):
            match statement:
                case ast.If(test=test, body=[ast.Raise(exc=ast.expr()) as refusal], orelse=[]):
                    pass
                case _:
                    continue
            try:
                check = _ParameterCheck(self, function).describe(test, refusal)
            except _NotComparableError:
                continue
            if check is not None and check not in seen:
                seen.add(check)
                yield _Refusal(
                    self._unit.path,
                    function.name,
                    statement.lineno,
                    statement.col_offset,
                    check,
                    reads=False,
                    in_route=in_route,
                )

    def _read_refusals(self, route: Function) -> Iterator[_Refusal]:
        seen: set[str] = set()
        for read in _refused_reads(route):
            if _awaits(read.value) or not isinstance(read.value, ast.Call):
                continue
            try:
                check = _ReadCheck(self, route, read).describe()
            except _NotComparableError:
                continue
            if check is not None and check not in seen:
                seen.add(check)
                yield _Refusal(self._unit.path, route.name, read.statement.lineno, read.statement.col_offset, check)

    def resolve(self, name: str) -> str:
        if name in self._own_names:
            raise _NotComparableError
        if (symbol := self._unit.imports.get(name)) is not None:
            return f"{symbol.module}.{symbol.name}".rstrip(".")
        if name in _BUILTINS:
            return name
        raise _NotComparableError

    def _injected(self, tree: ast.AST) -> Iterator[ast.expr]:
        for node in walk_ast(tree):
            match node:
                case ast.Call(func=marker, args=[dependency, *_]) if self._is_marker(marker):
                    yield dependency
                case ast.Call(func=marker, keywords=keywords) if self._is_marker(marker):
                    yield from (keyword.value for keyword in keywords if keyword.arg == "dependency")
                case _:
                    pass

    def _called(self, owner: ast.ClassDef) -> set[str]:
        calls = [node.func for node in walk_ast(owner) if isinstance(node, ast.Call)]
        if not any(self._imports.resolves(call, sources=_ROUTER_SOURCES, symbol="APIRouter") for call in calls):
            return set()
        return {name for call in calls if (name := self_field(call)) is not None}

    def _is_marker(self, node: ast.expr) -> bool:
        return any(self._imports.resolves(node, sources=_FASTAPI, symbol=marker) for marker in _MARKERS)

    def _guards(
        self,
        statements: Sequence[ast.stmt],
        names: Collection[str],
        owner: ast.ClassDef | None,
        *,
        injected: bool = True,
    ) -> Iterator[_Guard]:
        for function in statements:
            if not isinstance(function, _FUNCTIONS) or function.name not in names or not _can_be_shared(function):
                continue
            try:
                check = _Check(self, function, owner, injected=injected).describe()
            except _NotComparableError:
                continue
            if check is not None:
                yield _Guard(self._unit.path, function, check, injected)


def _is_route_decorator(decorator: ast.expr) -> bool:
    match decorator:
        case ast.Call(func=ast.Attribute(attr=method)) if method in HTTP_METHODS:
            path = route_path(decorator)
            return path is not None and (not path or path.startswith("/"))
        case _:
            return False


class _ParameterNames(ast.NodeTransformer):
    def __init__(self, module: _ModuleReader, function: Function) -> None:
        self._module = module
        self._parameters = {parameter.arg: parameter for parameter, _ in parameters_with_defaults(function.args)}
        self._assigned = frozenset(_local_names(function))

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id in self._assigned:
            raise _NotComparableError
        if (parameter := self._parameters.get(node.id)) is not None:
            return ast.Name(f"<{node.id}: {self._type(parameter.annotation)}>")
        return ast.Name(self._module.resolve(node.id))

    def _type(self, annotation: ast.expr | None) -> str:
        match annotation:
            case ast.Subscript(value=ast.Name(id=name), slice=ast.Tuple(elts=[declared, *_])) if (
                self._module.resolve(name) in _ANNOTATED
            ):
                pass
            case ast.expr() as declared:
                pass
            case None:
                raise _NotComparableError
        nodes = tuple(walk_ast(declared))
        if any(isinstance(node, ast.Constant) and isinstance(node.value, str) for node in nodes):
            raise _NotComparableError
        names = [self._module.resolve(node.id) for node in nodes if isinstance(node, ast.Name)]
        return f"{ast.unparse(declared)} {names}"


@final
class _ParameterCheck(_ParameterNames):
    def describe(self, condition: ast.expr, refusal: ast.Raise) -> str | None:
        reads_parameter = not self._names(condition).isdisjoint(self._parameters)
        if not reads_parameter or self._names(refusal) <= self._parameters.keys() | _BUILTINS:
            return None
        parts = [self.visit(copy.deepcopy(part)) for part in (condition, refusal)]
        return " ".join(map(ast.dump, parts))

    @staticmethod
    def _names(node: ast.AST) -> set[str]:
        return {item.id for item in walk_ast(node) if isinstance(item, ast.Name)}


@final
class _ReadCheck(_ParameterNames):
    def __init__(self, module: _ModuleReader, route: Function, read: _Read) -> None:
        super().__init__(module, route)
        self._read = read
        self._calls_import = False
        self._uses_value = False

    def describe(self) -> str | None:
        value = self.generic_visit(ast.Expr(copy.deepcopy(self._read.value)))
        if self._uses_value or not self._calls_import:
            return None
        condition = self.generic_visit(ast.Expr(copy.deepcopy(self._read.condition)))
        return f"{ast.dump(value)} {ast.dump(condition)}" if self._uses_value else None

    def visit_NamedExpr(self, node: ast.NamedExpr) -> ast.Name:
        return self.visit_Name(node.target)

    def visit_Call(self, node: ast.Call) -> ast.AST:
        root = node.func
        while isinstance(root, ast.Attribute):
            root = root.value
        self._calls_import |= (
            isinstance(root, ast.Name) and root.id not in self._parameters and root.id not in _BUILTINS
        )
        return self.generic_visit(node)

    @override
    def visit_Name(self, node: ast.Name) -> ast.Name:
        if node.id == self._read.name:
            self._uses_value = True
            return ast.Name("<value>")
        return super().visit_Name(node)


def _can_be_shared(function: Function) -> bool:
    nodes = [node for statement in function.body for node in walk_ast(statement)]
    return (
        not function.decorator_list
        and function.args.vararg is None
        and function.args.kwarg is None
        and any(isinstance(node, ast.Raise) for node in nodes)
        and not any(isinstance(node, _OPAQUE) for node in nodes)
    )


@final
class _Check(ast.NodeTransformer):
    def __init__(
        self, module: _ModuleReader, function: Function, owner: ast.ClassDef | None, *, injected: bool
    ) -> None:
        self._module = module
        self._function = function
        self._owner = owner
        self._injected = injected
        self._parameters = parameters_with_defaults(function.args)
        self._known = {
            parameter.arg: parameter.arg if injected or parameter.arg == "self" else f"<{position}>"
            for position, (parameter, _) in enumerate(self._parameters)
        }
        self._fields: dict[str, int] = {}
        self._uses_import = False
        for name in _local_names(function):
            self._known.setdefault(name, f"<{len(self._known)}>")

    def describe(self) -> str | None:
        absent = ast.Constant(...)
        request = [part or absent for parameter in self._parameters for part in self._request_parts(*parameter)]
        signature = self.generic_visit(ast.Tuple(copy.deepcopy(request)))
        self._uses_import = False
        body = self._function.body[ast.get_docstring(self._function) is not None :]
        check = self.generic_visit(ast.Module(copy.deepcopy(body), []))
        parameters = [self._known[parameter.arg] for parameter, _ in self._parameters]
        return f"{parameters} {ast.dump(signature)} {ast.dump(check)}" if self._uses_import else None

    def _request_parts(self, parameter: ast.arg, default: ast.expr | None) -> Sequence[ast.expr | None]:
        match parameter.annotation if self._injected else None:
            case ast.Constant(value=str()):
                raise _NotComparableError
            case annotation:
                return annotation, default

    def visit_Raise(self, node: ast.Raise) -> ast.Raise:
        return ast.copy_location(ast.Raise(), node)

    def visit_MatchAs(self, node: ast.MatchAs) -> ast.AST:
        return self._with_known_name(node)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> ast.AST:
        return self._with_known_name(node)

    def _with_known_name(self, node: ast.MatchAs | ast.ExceptHandler) -> ast.AST:
        if node.name is not None:
            node.name = self._known[node.name]
        return self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.AST:
        if node.value is None:
            return ast.Pass()
        return self.generic_visit(ast.Assign(targets=[node.target], value=node.value))

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        if self._owner is None or (field := self_field(node)) is None:
            return self.generic_visit(node)
        if not isinstance(node.ctx, ast.Load):
            raise _NotComparableError
        number = self._fields.setdefault(field, len(self._fields))
        return ast.Name(f"<self {number}: {self._field_type(self._owner, field)}>")

    def visit_Name(self, node: ast.Name) -> ast.Name:
        if self._owner is not None and node.id == "self":
            raise _NotComparableError
        if (known := self._known.get(node.id)) is not None:
            return ast.Name(known)
        self._uses_import |= node.id not in _BUILTINS
        return ast.Name(self._module.resolve(node.id))

    def _field_type(self, owner: ast.ClassDef, field: str) -> str:
        match [found for statement in owner.body for found in _field_annotations(statement, field)]:
            case [ast.expr() as annotation]:
                nodes = tuple(walk_ast(annotation))
            case _:
                raise _NotComparableError
        if any(isinstance(node, ast.Constant) and isinstance(node.value, str) for node in nodes):
            raise _NotComparableError
        names = [self._module.resolve(node.id) for node in nodes if isinstance(node, ast.Name)]
        return f"{ast.unparse(annotation)} {names}"


def _local_names(function: Function) -> Iterator[str]:
    for node in walk_ast(function):
        match node:
            case (
                ast.Name(id=name, ctx=ast.Store())
                | ast.MatchAs(name=str() as name)
                | ast.ExceptHandler(name=str() as name)
            ):
                yield name
            case _:
                pass


def _own_names(tree: ast.Module) -> Iterator[str]:
    for statement in tree.body:
        match statement:
            case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
                yield name
            case _:
                yield from assigned_names(walk_ast(statement))


def _field_annotations(statement: ast.stmt, field: str) -> Iterator[ast.expr | None]:
    match statement:
        case ast.AnnAssign(target=ast.Name(id=name), annotation=annotation) if name == field:
            yield annotation
        case ast.FunctionDef(name="__init__", args=arguments, body=body):
            parameters = {parameter.arg: parameter.annotation for parameter, _ in parameters_with_defaults(arguments)}
            for assignment in body:
                match assignment:
                    case ast.AnnAssign(target=target, value=ast.Name(id=name)) if self_field(target) == field:
                        yield parameters.get(name)
                    case ast.Assign(targets=[target], value=ast.Name(id=name)) if self_field(target) == field:
                        yield parameters.get(name)
                    case _:
                        pass
        case _:
            pass
