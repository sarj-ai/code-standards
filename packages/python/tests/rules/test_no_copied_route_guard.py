from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_copied_route_guard import NoCopiedRouteGuard


_IMPORTS = (
    "from typing import Annotated\n\nfrom fastapi import APIRouter, Depends, HTTPException, Query, Request, Security\n\n"
    "from app.flags import Flag, Limit, current_tenant\nfrom app.users import Staff, user_from\n\n\n"
)
_FLAG_CHECK = "if not self.enabled.on(current_tenant()):\n            raise HTTPException(404, 'Not found')"
_LOOKUP = (
    "match await self.users.find(name):\n            case Limit():\n                raise HTTPException(404, 'Unknown')\n"
    "            case Staff() as found:\n                return found"
)
_STAFF_CHECK = "if not isinstance(user_from(request), Staff):\n        raise HTTPException(403, 'Staff only')"


def _router(
    check: str = _FLAG_CHECK,
    *,
    kind: str = "Flag",
    definition: str = "async def _require_enabled(self) -> None:",
    injected: str = "Depends(self._require_enabled)",
    head: str = "",
) -> str:
    return (
        f"{_IMPORTS}{head}class Router:\n"
        f"    def __init__(self, enabled: {kind}, other: Flag) -> None:\n"
        "        self.enabled = enabled\n        self.other = other\n\n"
        f"    {definition}\n        {check}\n\n"
        "    def _allowed(self) -> bool:\n        return True\n\n"
        f"    def build(self) -> APIRouter:\n        return APIRouter(dependencies=[{injected}])\n"
    )


def _function(
    check: str = _STAFF_CHECK,
    *,
    parameters: str = "request: Request",
    injected: str = "Depends(staff_only)",
    head: str = "",
) -> str:
    return f"{_IMPORTS}{head}def staff_only({parameters}):\n    {check}\n\n\nrouter = APIRouter(dependencies=[{injected}])\n"


def _lookup(
    body: str = _LOOKUP,
    *,
    signature: str = "async def _user(self, name: str) -> Staff:",
    head: str = "",
    created: str = "APIRouter()",
    use: str = "return await self._user(name)",
) -> str:
    return (
        f"{_IMPORTS}{head}class Router:\n"
        "    def __init__(self, users: Flag, other: Flag) -> None:\n"
        "        self.users = users\n        self.other = other\n\n"
        f"    def build(self) -> APIRouter:\n        router = {created}\n\n"
        "        @router.get('/{name}')\n"
        f"        async def read(name: str) -> Staff:\n            {use}\n\n"
        "        return router\n\n"
        "    def _allowed(self) -> bool:\n        return True\n\n"
        f"    {signature}\n        {body}\n"
    )


def _findings(root: Path, modules: dict[str, str]) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\nversion = "1"\n',
        "app/__init__.py": "",
        "app/flags.py": "class Flag: ...\n\n\nclass Limit: ...\n\n\ndef current_tenant(): ...\n",
        "app/users.py": "class Staff: ...\n\n\ndef user_from(request): ...\n",
        "app/routers/__init__.py": "",
        **modules,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([NoCopiedRouteGuard.id], paths))


def test_documented_examples() -> None:
    verify_native_rule(NoCopiedRouteGuard, analyze)


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(_router(), _router(), id="same-error"),
        pytest.param(
            _router(),
            _router(_FLAG_CHECK.replace("HTTPException(404, 'Not found')", "LookupError")),
            id="other-error",
        ),
        pytest.param(_router(), _router(definition="def _require_enabled(self) -> None:"), id="sync-and-async"),
        pytest.param(
            _router(),
            _router(definition="async def _gate(self):", injected="Security(dependency=self._gate)"),
            id="other-name",
        ),
        pytest.param(_router(), _router(_FLAG_CHECK.replace("enabled", "other")), id="other-field-of-the-same-type"),
        pytest.param(_function(), _function(), id="module-level-function"),
        pytest.param(
            _function("user = user_from(request)\n    if user is None:\n        raise LookupError\n    return user"),
            _function("caller = user_from(request)\n    if caller is None:\n        raise KeyError\n    return caller"),
            id="other-local-names",
        ),
        pytest.param(
            _function(),
            _function('"""Refuse customers."""\n    ' + _STAFF_CHECK),
            id="docstring",
        ),
    ],
)
def test_reports_each_copy_of_a_check(tmp_path: Path, first: str, second: str) -> None:
    modules = {"app/routers/invoices.py": first, "app/routers/refunds.py": second}

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py", "app/routers/refunds.py"]


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(_router(_FLAG_CHECK.replace("not ", "")), id="other-condition"),
        pytest.param(_router(kind="Limit"), id="field-of-another-type"),
        pytest.param(_router(kind="'Flag'"), id="field-with-a-quoted-type"),
        pytest.param(_router(head="def current_tenant(): ...\n\n\n"), id="own-function-with-an-imported-name"),
        pytest.param(_router(injected=""), id="not-injected"),
        pytest.param(
            _router(definition="@cached\n    async def _require_enabled(self) -> None:"),
            id="decorated",
        ),
        pytest.param(
            _router(definition="async def _require_enabled(self, limit: Annotated[int, Query()]) -> None:"),
            id="one-more-parameter",
        ),
        pytest.param(
            _router(definition="async def _require_enabled(self, *names: str) -> None:"),
            id="variadic-parameter",
        ),
    ],
)
def test_ignores_a_check_that_may_differ(tmp_path: Path, second: str) -> None:
    modules = {"app/routers/invoices.py": _router(), "app/routers/refunds.py": second}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(
            _router("if current_tenant() and not self._allowed():\n            raise LookupError"),
            _router("if current_tenant() and not self._allowed():\n            raise LookupError"),
            id="own-method",
        ),
        pytest.param(
            _router("if not self.enabled:\n            raise LookupError"),
            _router("if not self.enabled:\n            raise LookupError"),
            id="no-imported-name-in-the-check",
        ),
        pytest.param(
            _router("if self.enabled.on(current_tenant()) and self.enabled.on(current_tenant()): raise LookupError"),
            _router("if self.enabled.on(current_tenant()) and self.other.on(current_tenant()): raise LookupError"),
            id="one-field-and-two-fields",
        ),
        pytest.param(_function("return user_from(request)"), _function("return user_from(request)"), id="no-refusal"),
        pytest.param(
            _function(parameters="request: Annotated[Request, Depends(user_from)]"),
            _function(parameters="request: Annotated[Request, Depends(current_tenant)]"),
            id="other-dependency-of-the-parameter",
        ),
        pytest.param(
            _function(parameters="request: 'Body'", head="class Body:\n    page: int\n\n\n"),
            _function(parameters="request: 'Body'", head="class Body:\n    name: str\n\n\n"),
            id="quoted-type-of-each-module",
        ),
        pytest.param(
            _function(parameters="request: Request, page: int = Query(1)"),
            _function(parameters="request: Request, page: int = Query(0)"),
            id="other-default",
        ),
        pytest.param(
            _function("def refuse():\n        raise LookupError\n    user_from(request) or refuse()"),
            _function("def refuse():\n        raise LookupError\n    user_from(request) or refuse()"),
            id="nested-function",
        ),
    ],
)
def test_ignores_checks_that_cannot_be_shared(tmp_path: Path, first: str, second: str) -> None:
    modules = {"app/routers/invoices.py": first, "app/routers/refunds.py": second}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    ("module", "source"),
    [
        pytest.param("tests/test_refunds.py", _router(), id="test"),
        pytest.param(
            "app/routers/refunds.py", _router().replace("from fastapi import", "from other import"), id="not-fastapi"
        ),
    ],
)
def test_ignores_copies_outside_production_routers(tmp_path: Path, module: str, source: str) -> None:
    assert _findings(tmp_path, {"app/routers/invoices.py": _router(), module: source}) == []


@pytest.mark.parametrize(
    ("first", "second"),
    [
        pytest.param(_lookup(), _lookup(), id="same-error"),
        pytest.param(
            _lookup(), _lookup(_LOOKUP.replace("HTTPException(404, 'Unknown')", "LookupError")), id="other-error"
        ),
        pytest.param(_lookup(), _lookup(_LOOKUP.replace("found", "staff")), id="other-capture-name"),
        pytest.param(
            _lookup(),
            _lookup(
                _LOOKUP.replace("(name)", "(key)"),
                signature="async def _member(self, key: 'Key') -> Staff:",
                use="return await self._member(name)",
            ),
            id="other-method-parameter-and-annotation",
        ),
        pytest.param(
            _lookup(), _lookup(_LOOKUP.replace("self.users", "self.other")), id="other-field-of-the-same-type"
        ),
        pytest.param(
            _lookup(
                "try:\n            return user_from(name)\n        except KeyError as error:\n            raise LookupError from error"
            ),
            _lookup(
                "try:\n            return user_from(name)\n        except KeyError as exc:\n            raise TypeError from exc"
            ),
            id="other-name-of-the-caught-error",
        ),
        pytest.param(
            _router(),
            _lookup(
                _FLAG_CHECK.replace("enabled", "users"),
                signature="def _require_enabled(self) -> None:",
                use="self._require_enabled()",
            ),
            id="injected-in-one-router-and-called-in-the-other",
        ),
    ],
)
def test_reports_each_copy_of_a_lookup_that_routes_call(tmp_path: Path, first: str, second: str) -> None:
    modules = {"app/routers/invoices.py": first, "app/routers/refunds.py": second}

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py", "app/routers/refunds.py"]


@pytest.mark.parametrize(
    "second",
    [
        pytest.param(_lookup(_LOOKUP.replace(".find(", ".search(")), id="other-store-method"),
        pytest.param(_lookup(_LOOKUP.replace("return found", "return found.owner")), id="other-result"),
        pytest.param(_lookup(_LOOKUP.replace("Limit()", "Limit() | None")), id="one-more-case"),
        pytest.param(_lookup(use="return Staff()"), id="never-called"),
        pytest.param(_lookup(created="make_router()"), id="class-that-creates-no-router"),
        pytest.param(_lookup(head="class Staff: ...\n\n\n"), id="own-class-with-an-imported-name"),
        pytest.param(
            _lookup(signature="async def _user(self, name: str = 'me') -> Staff:"),
            id="other-default",
        ),
        pytest.param(
            _lookup(signature="async def _user(self, first: str, name: str) -> Staff:"),
            id="other-parameter-position",
        ),
        pytest.param(
            _lookup(signature="@cached\n    async def _user(self, name: str) -> Staff:"),
            id="decorated",
        ),
    ],
)
def test_ignores_a_lookup_that_may_differ(tmp_path: Path, second: str) -> None:
    modules = {"app/routers/invoices.py": _lookup(), "app/routers/refunds.py": second}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("return user_from(name)", id="no-refusal"),
        pytest.param("if not name:\n            raise LookupError\n        return name", id="no-imported-name"),
        pytest.param(
            "if user_from(name) and not self._allowed():\n            raise LookupError", id="uses-another-method"
        ),
    ],
)
def test_ignores_equal_methods_that_are_not_a_shareable_lookup(tmp_path: Path, body: str) -> None:
    modules = {"app/routers/invoices.py": _lookup(body), "app/routers/refunds.py": _lookup(body)}

    assert _findings(tmp_path, modules) == []


def test_names_a_copy_with_the_same_use_first(tmp_path: Path) -> None:
    called = _lookup(
        _FLAG_CHECK.replace("enabled", "users"),
        signature="def _refuse(self) -> None:",
        use="self._refuse()",
    )
    modules = {"app/routers/a.py": called, "app/routers/b.py": _router(), "app/routers/c.py": _router()}

    assert _findings(tmp_path, modules) == ["app/routers/a.py", "app/routers/b.py", "app/routers/c.py"]
    messages = [item.message for item in analyze([NoCopiedRouteGuard.id], sorted(tmp_path.rglob("*.py")))]
    assert messages == [
        f"`{name}` makes the same check as `_require_enabled` in `{other}.py`; "
        f"share one {shared} that takes the error to raise."
        for name, other, shared in (
            ("_refuse", "b", "function"),
            ("_require_enabled", "c", "dependency"),
            ("_require_enabled", "b", "dependency"),
        )
    ]


def test_reports_one_module_with_two_copies_only_with_a_second_module(tmp_path: Path) -> None:
    twice = _function() + _function().replace(_IMPORTS, "").replace("staff_only", "employees_only")

    assert _findings(tmp_path, {"app/routers/invoices.py": twice}) == []


def test_suppression_on_one_copy(tmp_path: Path) -> None:
    kept = _router(definition="async def _require_enabled(self) -> None:  # sarj-noqa: SARJ836 -- separate product")
    modules = {"app/routers/invoices.py": _router(), "app/routers/refunds.py": kept}

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py"]


_READ = "order = await self.users.find(name)"
_REFUSE = "if order is None:\n                raise LookupError"


def _routes(*bodies: str, head: str = "", created: str = "APIRouter()") -> str:
    handlers = "".join(
        f"        @router.get('/{{name}}/{number}')\n"
        f"        async def read_{number}(name: str) -> Staff:\n            {body}\n            return Staff()\n\n"
        for number, body in enumerate(bodies)
    )
    return (
        f"{_IMPORTS}{head}class Router:\n"
        "    def __init__(self, users: Flag, other: Flag) -> None:\n"
        "        self.users = users\n        self.other = other\n\n"
        f"    def build(self) -> APIRouter:\n        router = {created}\n\n{handlers}        return router\n"
    )


_COPY = f"{_READ}\n            {_REFUSE}"


@pytest.mark.parametrize(
    "third",
    [
        pytest.param(_COPY, id="same-error"),
        pytest.param(_COPY.replace("LookupError", "HTTPException(404, 'Unknown')"), id="other-error"),
        pytest.param(_COPY.replace("order", "found"), id="other-name-of-the-value"),
        pytest.param(_COPY.replace("order =", "order: Staff | None ="), id="annotated-value"),
        pytest.param(
            f"{_COPY}\n            if not order.open:\n                raise LookupError", id="one-more-refusal"
        ),
        pytest.param(
            "if (order := await self.users.find(name)) is None:\n                raise LookupError", id="in-one-if"
        ),
        pytest.param(
            _COPY.replace("raise", "print(name)\n                raise"),
            id="other-statement-before-the-error",
        ),
        pytest.param(f"user_from(name)\n            {_COPY}\n            {_COPY}", id="twice-in-one-route"),
    ],
)
def test_reports_the_third_route_that_reads_and_refuses_the_same(tmp_path: Path, third: str) -> None:
    modules = {"app/routers/orders.py": _routes(_COPY, _COPY, third)}

    assert _findings(tmp_path, modules) == ["app/routers/orders.py"]


def test_names_the_first_two_routes_for_each_later_copy(tmp_path: Path) -> None:
    source = _routes(_COPY, "pass", _COPY, _COPY, _COPY)
    assert _findings(tmp_path, {"app/routers/orders.py": source}) == ["app/routers/orders.py"] * 2

    found = analyze([NoCopiedRouteGuard.id], [tmp_path / "app/routers/orders.py"])
    assert [(source.splitlines()[item.line - 1].strip(), item.message) for item in found] == [
        (
            _READ,
            (
                f"`{name}` reads and refuses with the same code as `read_0` and `read_2`; "
                "move that code to one function that returns what was read."
            ),
        )
        for name in ("read_3", "read_4")
    ]


@pytest.mark.parametrize(
    "third",
    [
        pytest.param("pass", id="only-two-copies"),
        pytest.param(_COPY.replace("find", "search"), id="other-method"),
        pytest.param(_COPY.replace("self.users", "self.other"), id="other-field"),
        pytest.param(_COPY.replace("(name)", "(name, name)"), id="other-argument"),
        pytest.param(_COPY.replace("is None", "is not None"), id="other-condition"),
        pytest.param(_COPY.replace("await ", ""), id="nothing-awaited"),
        pytest.param(_COPY.replace("raise LookupError", "return Staff()"), id="answer-instead-of-an-error"),
        pytest.param(f"{_COPY}\n            else:\n                user_from(name)", id="else-branch"),
        pytest.param(
            f"{_READ}\n            user_from(name)\n            {_REFUSE}", id="something-between-read-and-refusal"
        ),
        pytest.param(
            _COPY.replace("order is None", "(found := user_from(order)) is None"), id="condition-on-another-value"
        ),
        pytest.param(
            "async def later():\n                " + _COPY.replace("\n", "\n    "),
            id="nested-function",
        ),
    ],
)
def test_ignores_a_third_route_that_differs(tmp_path: Path, third: str) -> None:
    assert _findings(tmp_path, {"app/routers/orders.py": _routes(_COPY, _COPY, third)}) == []


def test_ignores_routes_of_two_classes(tmp_path: Path) -> None:
    second = _routes(_COPY, _COPY).removeprefix(_IMPORTS).replace("class Router", "class OtherRouter")

    assert _findings(tmp_path, {"app/routers/orders.py": f"{_routes(_COPY, _COPY)}\n\n{second}"}) == []


def test_reports_module_level_routes(tmp_path: Path) -> None:
    handlers = "".join(
        f"\n\n@router.get('/{number}')\nasync def read_{number}(name: str) -> None:\n"
        "    if not (user := await user_from(name)):\n        raise LookupError\n"
        for number in range(3)
    )
    source = f"{_IMPORTS}router = APIRouter()\n{handlers}"

    assert _findings(tmp_path, {"app/routers/orders.py": source}) == ["app/routers/orders.py"]


@pytest.mark.parametrize(
    ("module", "source"),
    [
        pytest.param("tests/test_orders.py", _routes(_COPY, _COPY, _COPY), id="test"),
        pytest.param("app/routers/orders.py", _routes(_COPY, _COPY, _COPY, created="make()"), id="not-a-router"),
        pytest.param(
            "app/routers/orders.py",
            _routes(_COPY, _COPY, _COPY.replace(_READ, f"{_READ}  # sarj-noqa: SARJ836 -- other product")),
            id="suppressed",
        ),
    ],
)
def test_ignores_copied_reads_outside_checked_routes(tmp_path: Path, module: str, source: str) -> None:
    assert _findings(tmp_path, {module: source}) == []


_CALLER = "staff = user_from(request)\n    if not staff:\n        raise HTTPException(400, 'Unknown')"


def _caller_routes(
    *bodies: str, parameters: str = "request: Request", head: str = "", created: str = "APIRouter()"
) -> str:
    return f"{_IMPORTS}{head}router = {created}\n" + "".join(
        f"\n\n@router.get('/{number}')\nasync def read_{number}({parameters}) -> None:\n    {body}\n"
        for number, body in enumerate(bodies)
    )


@pytest.mark.parametrize(
    "other",
    [
        pytest.param(_CALLER, id="same-error"),
        pytest.param(_CALLER.replace("HTTPException(400, 'Unknown')", "LookupError"), id="other-error"),
        pytest.param(_CALLER.replace("staff", "caller"), id="other-name-of-the-value"),
        pytest.param("if not (staff := user_from(request)):\n        raise LookupError", id="in-one-if"),
        pytest.param(f"current_tenant()\n    {_CALLER}", id="after-another-statement"),
        pytest.param(f"{_CALLER}\n    {_CALLER}", id="twice-in-one-route"),
    ],
)
def test_reports_each_route_that_refuses_the_same_caller(tmp_path: Path, other: str) -> None:
    modules = {
        "app/routers/invoices.py": _caller_routes(_CALLER, "pass", _CALLER),
        "app/routers/refunds.py": _caller_routes(other),
    }

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py"] * 2 + ["app/routers/refunds.py"]


def test_names_two_other_routes_that_refuse_the_same_caller(tmp_path: Path) -> None:
    first, second = _caller_routes(_CALLER, _CALLER), _caller_routes(_CALLER)
    assert len(_findings(tmp_path, {"app/routers/invoices.py": first, "app/routers/refunds.py": second})) == 3

    paths = sorted(tmp_path.rglob("*.py"))
    [found] = [item for item in analyze([NoCopiedRouteGuard.id], paths) if item.path.name == "refunds.py"]
    assert second.splitlines()[found.line - 1].strip() == "staff = user_from(request)"
    assert found.message == (
        "`read_0` reads and refuses with the same code as `read_0` in `invoices.py` and `read_1` in `invoices.py`; "
        "call one function that returns the value or raises."
    )


@pytest.mark.parametrize(
    "third",
    [
        pytest.param(_caller_routes("pass"), id="only-two-copies"),
        pytest.param(_caller_routes(_CALLER.replace("not staff", "staff is None")), id="other-condition"),
        pytest.param(_caller_routes(_CALLER.replace("not staff", "not request")), id="condition-without-the-value"),
        pytest.param(_caller_routes(_CALLER.replace("user_from(request)", "Staff(request)")), id="other-function"),
        pytest.param(_caller_routes(_CALLER.replace("(request)", "(request, 1)")), id="other-argument"),
        pytest.param(_caller_routes(_CALLER.replace("raise ", "return ")), id="answer-instead-of-an-error"),
        pytest.param(
            _caller_routes(_CALLER.replace("\n    if", "\n    current_tenant()\n    if")),
            id="something-between-read-and-refusal",
        ),
        pytest.param(_caller_routes(f"{_CALLER}\n    else:\n        current_tenant()"), id="else-branch"),
        pytest.param(_caller_routes(_CALLER, parameters="request: Staff"), id="parameter-of-another-type"),
        pytest.param(_caller_routes(_CALLER, parameters="request: 'Request'"), id="parameter-with-a-quoted-type"),
        pytest.param(_caller_routes(_CALLER, parameters="request"), id="parameter-without-a-type"),
        pytest.param(
            _caller_routes(f"request = current_tenant()\n    {_CALLER}"), id="parameter-that-the-route-replaces"
        ),
        pytest.param(
            _caller_routes(_CALLER.replace("not staff", "(found := Staff(staff)) is None")),
            id="condition-on-another-value",
        ),
        pytest.param(
            _caller_routes(_CALLER, head="def user_from(request): ...\n\n\n"), id="own-function-with-an-imported-name"
        ),
        pytest.param(
            _caller_routes(_CALLER).replace("@router.get('/0')", "@cached.get('0')"), id="decorator-that-adds-no-route"
        ),
        pytest.param(_caller_routes(_CALLER).replace("@router.get('/0')\n", ""), id="helper"),
    ],
)
def test_ignores_a_route_that_may_refuse_other_callers(tmp_path: Path, third: str) -> None:
    modules = {"app/routers/invoices.py": _caller_routes(_CALLER, _CALLER), "app/routers/refunds.py": third}

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(
            "found = request.headers.get('x')\n    if not found:\n        raise LookupError", id="no-imported-call"
        ),
        pytest.param("found = str(request)\n    if not found:\n        raise LookupError", id="built-in-call"),
        pytest.param("found = Staff\n    if not found:\n        raise LookupError", id="no-call"),
        pytest.param(
            "found = request\n    found = user_from(found)\n    if not found:\n        raise LookupError",
            id="value-read-from-an-earlier-one",
        ),
    ],
)
def test_ignores_reads_without_an_imported_function(tmp_path: Path, body: str) -> None:
    assert _findings(tmp_path, {"app/routers/invoices.py": _caller_routes(body, body, body)}) == []


_ALLOWED = "if not allows(name):\n        raise HTTPException(403, 'Not yours')"
_SCOPE = "name: str, allows: Flag"


def _helper(body: str = _ALLOWED, *, parameters: str = _SCOPE) -> str:
    return f"\n\ndef _scoped({parameters}) -> None:\n    {body}\n"


@pytest.mark.parametrize(
    ("body", "parameters"),
    [
        pytest.param(_ALLOWED, _SCOPE, id="same-check"),
        pytest.param(f"current_tenant()\n    {_ALLOWED}\n    current_tenant()", _SCOPE, id="between-other-statements"),
        pytest.param(f"{_ALLOWED}\n    {_ALLOWED}", _SCOPE, id="twice-in-one-route"),
        pytest.param(
            _ALLOWED, "name: Annotated[str, Query()], allows: Annotated[Flag, Depends(Flag)]", id="annotated-parameters"
        ),
        pytest.param(
            "with current_tenant():\n        if not allows(name):\n            raise HTTPException(403, 'Not yours')",
            _SCOPE,
            id="inside-another-statement",
        ),
    ],
)
def test_reports_each_route_with_the_same_parameter_refusal(tmp_path: Path, body: str, parameters: str) -> None:
    modules = {
        "app/routers/invoices.py": _caller_routes(_ALLOWED, "pass", _ALLOWED, parameters=_SCOPE),
        "app/routers/refunds.py": _caller_routes(body, parameters=parameters),
    }

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py"] * 2 + ["app/routers/refunds.py"]


def test_counts_a_helper_with_the_same_parameter_refusal_but_reports_only_routes(tmp_path: Path) -> None:
    routes = _caller_routes(_ALLOWED, parameters=_SCOPE)
    modules = {"app/routers/invoices.py": routes + _helper(), "app/routers/refunds.py": routes}

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py", "app/routers/refunds.py"]
    paths = sorted(tmp_path.rglob("*.py"))
    [found] = [item for item in analyze([NoCopiedRouteGuard.id], paths) if item.path.name == "refunds.py"]
    assert routes.splitlines()[found.line - 1].strip() == "if not allows(name):"
    assert found.message == (
        "`read_0` refuses on the same condition and with the same error as `read_0` in `invoices.py` and "
        "`_scoped` in `invoices.py`; call one function that makes this check."
    )


@pytest.mark.parametrize(
    ("body", "parameters", "head"),
    [
        pytest.param("pass", _SCOPE, "", id="only-two-copies"),
        pytest.param(_ALLOWED.replace("not ", ""), _SCOPE, "", id="other-condition"),
        pytest.param(_ALLOWED.replace("403", "404"), _SCOPE, "", id="other-error"),
        pytest.param(_ALLOWED.replace("raise ", "return "), _SCOPE, "", id="answer-instead-of-an-error"),
        pytest.param(_ALLOWED.replace("raise ", "name = ''\n        raise "), _SCOPE, "", id="more-than-a-refusal"),
        pytest.param(f"{_ALLOWED}\n    else:\n        current_tenant()", _SCOPE, "", id="else-branch"),
        pytest.param(f"name = str(name)\n    {_ALLOWED}", _SCOPE, "", id="parameter-that-the-route-replaces"),
        pytest.param(_ALLOWED, "name: str, allows: Limit", "", id="parameter-of-another-type"),
        pytest.param(_ALLOWED, "name: str, allows: 'Flag'", "", id="parameter-with-a-quoted-type"),
        pytest.param(_ALLOWED, "name, allows: Flag", "", id="parameter-without-a-type"),
        pytest.param(
            _ALLOWED, _SCOPE, "class HTTPException(Exception): ...\n\n\n", id="own-error-with-an-imported-name"
        ),
        pytest.param(_ALLOWED, _SCOPE, "class Annotated: ...\n\n\nclass Flag: ...\n\n\n", id="own-type"),
    ],
)
def test_ignores_a_parameter_refusal_that_may_differ(tmp_path: Path, body: str, parameters: str, head: str) -> None:
    modules = {
        "app/routers/invoices.py": _caller_routes(_ALLOWED, _ALLOWED, parameters=_SCOPE),
        "app/routers/refunds.py": _caller_routes(body, parameters=parameters, head=head),
    }

    assert _findings(tmp_path, modules) == []


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("if not name:\n        raise ValueError('name')", id="built-in-error"),
        pytest.param("if not current_tenant():\n        raise HTTPException(404)", id="no-parameter"),
        pytest.param("found = Staff\n    if found is name:\n        raise HTTPException(404)", id="local-value"),
        pytest.param("if not limits(name):\n        raise HTTPException(404)", id="own-value"),
    ],
)
def test_ignores_refusals_that_no_shared_function_takes_over(tmp_path: Path, body: str) -> None:
    source = _caller_routes(body, body, body, parameters=_SCOPE, head="limits = Limit()\n")

    assert _findings(tmp_path, {"app/routers/invoices.py": source}) == []


def test_ignores_helpers_with_the_same_parameter_refusal(tmp_path: Path) -> None:
    module = _caller_routes("pass") + _helper()

    assert _findings(tmp_path, {f"app/routers/{name}.py": module for name in ("a", "b", "c")}) == []


def test_suppression_on_one_parameter_refusal(tmp_path: Path) -> None:
    kept = _ALLOWED.replace(":", ":  # sarj-noqa: SARJ836 -- other product", 1)
    modules = {
        "app/routers/invoices.py": _caller_routes(_ALLOWED, _ALLOWED, parameters=_SCOPE),
        "app/routers/refunds.py": _caller_routes(kept, parameters=_SCOPE),
    }

    assert _findings(tmp_path, modules) == ["app/routers/invoices.py"] * 2


@pytest.mark.parametrize(
    ("module", "source"),
    [
        pytest.param("tests/test_refunds.py", _caller_routes(_CALLER), id="test"),
        pytest.param(
            "app/routers/refunds.py",
            _caller_routes(_CALLER.replace("(request)", "(request)  # sarj-noqa: SARJ836 -- other product", 1)),
            id="suppressed",
        ),
    ],
)
def test_ignores_refused_callers_outside_checked_routes(tmp_path: Path, module: str, source: str) -> None:
    modules = {"app/routers/invoices.py": _caller_routes(_CALLER), module: source, "app/routers/orders.py": ""}

    assert _findings(tmp_path, modules) == []


def test_ignores_refused_callers_in_unlinked_packages(tmp_path: Path) -> None:
    package = '[project]\nname = "{name}"\nversion = "1"\n'
    routes = _caller_routes(_CALLER, _CALLER).replace("app.", "{name}.")
    modules = {
        f"{name}/{path}": source.replace("{name}", "shared")
        for name in ("orders", "billing")
        for path, source in {
            "pyproject.toml": package.format(name=name),
            f"{name}/__init__.py": "",
            f"{name}/routes.py": routes,
        }.items()
    }

    assert _findings(tmp_path, modules) == []


_ACCESS = (
    "from http import HTTPStatus\n\nfrom fastapi import HTTPException, Request\n\nfrom app.users import Staff, user_from\n\n\n"
    "def require_staff(*, detail: str):\n    def dependency(request: Request):\n"
    "        caller = user_from(request)\n        if not isinstance(caller, Staff):\n"
    "            raise HTTPException(HTTPStatus.FORBIDDEN, detail)\n        return caller\n\n    return dependency\n"
)
_ACCESS_WITH_HELPER = _ACCESS.replace("raise HTTPException(HTTPStatus.FORBIDDEN, detail)", "raise _refused(detail)") + (
    "\n\ndef _refused(detail: str):\n    return HTTPException(status_code=403, detail=detail)\n"
)
_WRITTEN_OUT = "if not isinstance(user_from(request), Staff):\n        raise HTTPException(403, 'Staff only')"
_INJECTED = _WRITTEN_OUT.replace("user_from(request)", "caller")


def _route(body: str = _WRITTEN_OUT, *, parameters: str = "request: Request", head: str = "") -> str:
    return (
        f"{_IMPORTS}from app import users\n\n{head}router = APIRouter()\n\n\n"
        f"@router.get('/refunds')\ndef refunds({parameters}) -> None:\n    {body}\n    current_tenant()\n"
    )


@pytest.mark.parametrize("access", [_ACCESS, _ACCESS_WITH_HELPER])
@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_route(), id="read-in-the-condition"),
        pytest.param(
            _route("user = user_from(request)\n    " + _INJECTED.replace("caller", "user")),
            id="read-before-the-condition",
        ),
        pytest.param(_route(_WRITTEN_OUT.replace("request", "http"), parameters="http: Request"), id="other-name"),
        pytest.param(_route(_INJECTED, parameters="caller: Annotated[Staff, Security(user_from)]"), id="annotated"),
        pytest.param(_route(_INJECTED, parameters="caller: Staff = Depends(user_from)"), id="default"),
        pytest.param(
            _route(_WRITTEN_OUT.replace("Staff)", "users.Staff)").replace("user_from", "users.user_from")),
            id="names-read-from-the-module",
        ),
        pytest.param(
            _route(
                _WRITTEN_OUT.replace("403, 'Staff only'", "detail=REFUSED, status_code=status.HTTP_403_FORBIDDEN"),
                head="from fastapi import status\n\nREFUSED = 'Staff only'\n",
            ),
            id="named-status-and-error",
        ),
        pytest.param(_function(), id="own-dependency"),
        pytest.param(
            _function(f"{_STAFF_CHECK}\n    if not current_tenant():\n        raise LookupError"), id="first-check"
        ),
    ],
)
def test_reports_a_check_that_a_function_already_builds(tmp_path: Path, access: str, source: str) -> None:
    assert _findings(tmp_path, {"app/access.py": access, "app/routers/refunds.py": source}) == [
        "app/routers/refunds.py"
    ]


def test_names_the_function_that_builds_the_check_instead_of_a_copy(tmp_path: Path) -> None:
    routers = {"app/routers/invoices.py": _function(), "app/routers/refunds.py": _function()}

    assert _findings(tmp_path, {"app/access.py": _ACCESS, **routers}) == list(routers)
    found = analyze([NoCopiedRouteGuard.id], sorted(tmp_path.rglob("*.py")))
    assert {(item.line, item.message) for item in found} == {
        (
            _function().splitlines().index("    if not isinstance(user_from(request), Staff):") + 1,
            (
                "`staff_only` writes out the check that `require_staff(detail=...)` in `app.access` makes; "
                "use what that returns as the dependency."
            ),
        )
    }


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_route(_WRITTEN_OUT.replace("not ", "")), id="other-condition"),
        pytest.param(_route(_WRITTEN_OUT.replace("Staff)", "Limit)")), id="other-class"),
        pytest.param(_route(_WRITTEN_OUT.replace("403", "404")), id="other-status"),
        pytest.param(_route(_WRITTEN_OUT.replace("'Staff only'", "'Staff only', {'X': '1'}")), id="headers"),
        pytest.param(_route(_WRITTEN_OUT.replace("'Staff only'", "{'code': 'staff'}")), id="structured-error"),
        pytest.param(
            _route(_WRITTEN_OUT.replace("'Staff only'", "REFUSED"), head="REFUSED = {'code': 'staff'}\n\n"),
            id="named-structured-error",
        ),
        pytest.param(_route(_WRITTEN_OUT.replace("'Staff only'", "f'Not {request.url}'")), id="error-from-the-request"),
        pytest.param(_route(_WRITTEN_OUT.replace("HTTPException(403, 'Staff only')", "LookupError")), id="other-error"),
        pytest.param(_route(f"current_tenant()\n    {_WRITTEN_OUT}"), id="later-in-the-function"),
        pytest.param(
            _route(
                "request = user_from(request)\n    " + _INJECTED.replace("caller", "request"),
                parameters="request: Staff",
            ),
            id="value-replaced-by-itself",
        ),
        pytest.param(_route(_WRITTEN_OUT.replace("Staff)", "Staff) and request.url")), id="reads-the-request-too"),
        pytest.param(_route(f"{_WRITTEN_OUT}\n    else:\n        current_tenant()"), id="else-branch"),
        pytest.param(_route(parameters="request: Staff"), id="not-the-request"),
        pytest.param(_route(_WRITTEN_OUT.replace("(request)", "(request, 1)")), id="other-arguments"),
        pytest.param(
            _route(_INJECTED, parameters="caller: Annotated[Staff, Security(user_from, scopes=['a'])]"), id="scopes"
        ),
        pytest.param(
            _route(_INJECTED, parameters="caller: Annotated[Staff, Depends(current_tenant)]"), id="other-value"
        ),
        pytest.param(_route(_INJECTED, parameters="caller: Staff"), id="value-from-the-request-body"),
        pytest.param(_route(head="def user_from(request): ...\n\n\n"), id="own-function-with-an-imported-name"),
        pytest.param(_route().replace("APIRouter()", "current_tenant()"), id="not-a-router-module"),
        pytest.param(_route(_WRITTEN_OUT.replace(":", ":  # sarj-noqa: SARJ836 -- other product", 1)), id="suppressed"),
        pytest.param(
            _function().replace("(request: Request):", "(request: Request):  # sarj-noqa: SARJ836 -- other product"),
            id="suppressed-on-the-function",
        ),
    ],
)
def test_ignores_a_check_that_the_function_does_not_build(tmp_path: Path, source: str) -> None:
    assert _findings(tmp_path, {"app/access.py": _ACCESS, "app/routers/refunds.py": source}) == []


@pytest.mark.parametrize(
    "access",
    [
        pytest.param(_ACCESS.replace("require_staff", "_require_staff"), id="private"),
        pytest.param(_ACCESS.replace("def require", "@cached\ndef require"), id="decorated"),
        pytest.param(_ACCESS.replace("*, detail: str", "*, detail: str, role: str"), id="another-required-value"),
        pytest.param(_ACCESS.replace("detail: str", "detail: Staff"), id="error-of-another-type"),
        pytest.param(_ACCESS.replace(", detail)", ", 'Staff only')"), id="fixed-error"),
        pytest.param(
            _ACCESS.replace("        return caller\n", "        return caller.name\n"), id="returns-something-else"
        ),
        pytest.param(
            _ACCESS.replace("        return caller\n", "        if caller.gone:\n            raise LookupError\n"),
            id="second-check",
        ),
        pytest.param(_ACCESS.replace("(request: Request)", "(request: Request, page: int)"), id="another-parameter"),
        pytest.param("from app.routers.refunds import refunds\n" + _ACCESS, id="imports-the-router"),
    ],
)
def test_ignores_a_function_that_cannot_replace_the_check(tmp_path: Path, access: str) -> None:
    assert _findings(tmp_path, {"app/access.py": access, "app/routers/refunds.py": _route()}) == []


def test_ignores_a_function_in_the_same_module_or_in_test_support(tmp_path: Path) -> None:
    together = _route(head="from http import HTTPStatus\n\n") + _ACCESS.partition("\n\n\n")[2]
    modules = {"app/routers/refunds.py": together, "tests/access.py": _ACCESS, "app/routers/orders.py": _route()}

    assert _findings(tmp_path, modules) == ["app/routers/orders.py"]
