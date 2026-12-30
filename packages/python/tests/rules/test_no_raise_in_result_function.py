from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_raise_in_result_function import NoRaiseInResultFunction


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_RESULT = """from dataclasses import dataclass
from typing import Literal
@dataclass(frozen=True, slots=True)
class Success[T]:
    value: T
    kind: Literal['success'] = 'success'
@dataclass(frozen=True, slots=True)
class Failure[E]:
    error: E
    kind: Literal['failure'] = 'failure'
type Result[T, E] = Success[T] | Failure[E]
"""
_ERRORS = """class AppError(Exception): ...
class NotFound(AppError): ...
class Missing(KeyError): ...
class Invariant(AssertionError): ...
class Stub(NotImplementedError): ...
class Halt(BaseException): ...
class Vendor(HTTPException): ...
"""
_IMPORTS = """from collections.abc import Awaitable, Coroutine
from typing import Any
from app.errors import AppError, Halt, Invariant, Missing, NotFound, Stub, Vendor
from app.result import Failure, Result, Success
"""


def _check(tmp_path: Path, source: str, *, name: str = "store.py") -> list[Diagnostic]:
    package = tmp_path / "app"
    package.mkdir()
    (tmp_path / "pyproject.toml").write_text("[project]\nname='outcomes'\nversion='0.0.0'\n")
    (package / "__init__.py").touch()
    (package / "result.py").write_text(_RESULT)
    (package / "errors.py").write_text(_ERRORS)
    path = package / name
    path.write_text(_IMPORTS + source)
    return analyze([NoRaiseInResultFunction.id], sorted(package.glob("*.py")))


@pytest.mark.parametrize(
    "source",
    [
        "def f() -> Result[int, str]:\n    raise NotFound('x')\n",
        "def f() -> Result[int, str]:\n    raise NotFound\n",
        "def f() -> Result[int, str]:\n    raise Missing('x')\n",
        "def f() -> 'Result[int, str]':\n    raise NotFound('x')\n",
        "async def f() -> Result[int, str]:\n    raise NotFound('x')\n",
        "def f() -> Success[int] | Failure[str]:\n    raise NotFound('x')\n",
        "type Loaded = Result[int, str]\ndef f() -> Loaded:\n    raise NotFound('x')\n",
        "def f() -> Awaitable[Result[int, str]]:\n    raise NotFound('x')\n",
        "def f() -> Coroutine[Any, Any, Result[int, str]]:\n    raise NotFound('x')\n",
        "import app.result as r\ndef f() -> r.Result[int, str]:\n    raise NotFound('x')\n",
        "class Local(Exception): ...\ndef f() -> Result[int, str]:\n    raise Local\n",
        "def f() -> Result[int, str]:\n    try:\n        go()\n    except OSError as e:\n        raise NotFound('x') from e\n",
        "def f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except ValueError:\n        return Failure('x')\n",
        "def f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except Exception:\n        undo()\n        raise\n",
        "def f() -> Result[int, str]:\n    try:\n        go()\n    except NotFound:\n        raise NotFound('again')\n",
    ],
)
def test_application_error_raised_beside_a_result(tmp_path: Path, source: str) -> None:
    (finding,) = _check(tmp_path, source)
    assert finding.severity is Severity.WARNING
    assert "raise" in (_IMPORTS + source).splitlines()[finding.line - 1]


@pytest.mark.parametrize(
    "source",
    [
        "def f() -> int:\n    raise NotFound('x')\n",
        "def f() -> dict[str, Result[int, str]]:\n    raise NotFound('x')\n",
        "def f():\n    raise NotFound('x')\n",
        "def f[Result](x: Result) -> Result:\n    raise NotFound('x')\n",
        "from vendor import Result\ndef f() -> Result[int, str]:\n    raise NotFound('x')\n",
        "def f() -> Result[int, str]:\n    raise AssertionError('x')\n",
        "def f() -> Result[int, str]:\n    raise Invariant('x')\n",
        "def f() -> Result[int, str]:\n    raise NotImplementedError\n",
        "def f() -> Result[int, str]:\n    raise Stub\n",
        "def f() -> Result[int, str]:\n    raise Halt\n",
        "def f() -> Result[int, str]:\n    raise Vendor\n",
        "def f() -> Result[int, str]:\n    raise ValueError('x')\n",
        "from psycopg import Rollback\ndef f() -> Result[int, str]:\n    raise Rollback\n",
        "import asyncio\nasync def f() -> Result[int, str]:\n    raise asyncio.CancelledError\n",
        "def f(error: AppError) -> Result[int, str]:\n    raise error\n",
        "def f(NotFound) -> Result[int, str]:\n    raise NotFound\n",
        "def f() -> Result[int, str]:\n    try:\n        go()\n    except NotFound:\n        raise\n",
        "def f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except AppError:\n        return Failure('x')\n",
        "def f() -> Result[int, str]:\n    try:\n        raise Missing('x')\n    except (OSError, LookupError):\n        return Failure('x')\n",
        "def f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except:\n        return Failure('x')\n",
        "ERRORS = (NotFound,)\ndef f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except ERRORS:\n        return Failure('x')\n",
        "def f() -> Result[int, str]:\n    try:\n        raise NotFound('x')\n    except* NotFound:\n        pass\n    return Failure('x')\n",
        "def f() -> Result[int, str]:\n    def g() -> int:\n        raise NotFound('x')\n    return Success(g())\n",
        "def f() -> Result[int, str]:\n    raise NotFound('x')  # sarj-noqa: SARJ829 -- example\n",
    ],
)
def test_other_raises_are_left_alone(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_tests_are_not_checked(tmp_path: Path) -> None:
    source = "def f() -> Result[int, str]:\n    raise NotFound('x')\n"
    assert _check(tmp_path, source, name="test_store.py") == []


def test_domain_state_with_a_failed_variant_is_not_a_result(tmp_path: Path) -> None:
    source = """from dataclasses import dataclass
from typing import Literal
@dataclass(frozen=True)
class Done:
    kind: Literal['success']
@dataclass(frozen=True)
class Failed:
    kind: Literal['failure']
def load_job() -> Done | Failed:
    raise NotFound('x')
"""
    assert _check(tmp_path, source) == []


_HELPER = """class Store:
    async def replace(self) -> Result[int, str]:
        {call}
        return Success(1)
    async def _write(self) -> int:
        raise NotFound('x')
"""


@pytest.mark.parametrize("call", ["await self._write()", "[row for row in await self._write()]"])
def test_private_helper_failure_is_reported_at_the_call(tmp_path: Path, call: str) -> None:
    (finding,) = _check(tmp_path, _HELPER.format(call=call))
    assert finding.line == len(_IMPORTS.splitlines()) + 3
    assert "`replace` returns a Result but calls `_write`, which raises NotFound" in finding.message


@pytest.mark.parametrize(
    "source",
    [
        _HELPER.format(call="spawn(self._write())"),
        _HELPER.format(call="await self.other._write()"),
        _HELPER.format(
            call="try:\n            await self._write()\n        except NotFound:\n            return Failure('x')"
        ),
        _HELPER.format(call="await self._write()").replace("_write", "write"),
        _HELPER.format(call="await self._write()").replace("-> Result[int, str]", "-> Success[int]"),
        _HELPER.format(call="await self._write()").replace(
            "raise NotFound('x')",
            "try:\n            raise NotFound('x')\n        except NotFound:\n            return 1",
        ),
    ],
)
def test_unproven_or_handled_helper_failure_is_accepted(tmp_path: Path, source: str) -> None:
    assert _check(tmp_path, source) == []


def test_helper_with_its_own_result_is_reported_once(tmp_path: Path) -> None:
    source = _HELPER.format(call="await self._write()").replace("-> int", "-> Result[int, str]")
    (finding,) = _check(tmp_path, source)
    assert "`_write` returns a Result but raises NotFound" in finding.message


def test_open_transaction_keeps_its_rollback(tmp_path: Path) -> None:
    source = "async def f(conn) -> Result[int, str]:\n    async with conn.transaction():\n        raise NotFound('x')\n"
    (finding,) = _check(tmp_path, source)
    assert "raise Rollback" in finding.message
