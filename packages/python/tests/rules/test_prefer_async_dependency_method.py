from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.prefer_async_dependency_method import PreferAsyncDependencyMethod


if TYPE_CHECKING:
    from sarj_python_lint.rule_base import Diagnostic, RuleExample


_HEAD = "from fastapi import APIRouter, Depends, Security\n\nclass Routes:\n"


def _check(body: str, *, path: str = "app/routes.py") -> list[Diagnostic]:
    return PreferAsyncDependencyMethod().check(Path(path), _HEAD + body)


@pytest.mark.parametrize(
    "example",
    tuple(PreferAsyncDependencyMethod.public_examples().values()),
    ids=tuple(PreferAsyncDependencyMethod.public_examples()),
)
def test_public_documentation_examples_are_executable(example: RuleExample) -> None:
    assert (
        len(PreferAsyncDependencyMethod().check(Path(example.focus_path), example.focus_source))
        == example.expected_count
    )


@pytest.mark.parametrize(
    "injection",
    [
        "Depends(self._caller)",
        "Depends(dependency=self._caller)",
        "Security(self._caller)",
        "Security(dependency=self._caller)",
    ],
    ids=["depends-positional", "depends-keyword", "security-positional", "security-keyword"],
)
def test_reports_sync_method_injected_into_a_route(injection: str) -> None:
    body = (
        "    def _caller(self) -> str:\n        return self.name\n\n"
        "    def build(self) -> APIRouter:\n        router = APIRouter()\n\n"
        f"        @router.get('/')\n        async def read(caller: str = {injection}) -> str:\n"
        "            return caller\n\n        return router\n"
    )
    [finding] = _check(body)
    assert finding.code == "SARJ764"
    assert finding.severity is Severity.ERROR
    assert finding.line == 4


def test_ignores_look_alikes(subtests: pytest.Subtests) -> None:
    for case, body in [
        (
            "async",
            "    async def _gate(self) -> None:\n        pass\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        ),
        (
            "sleeps",
            "    def _gate(self) -> None:\n        time.sleep(1)\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        ),
        (
            "reads-file",
            "    def _gate(self) -> str:\n        return open(self.path).read()\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        ),
        (
            "generator",
            "    def _session(self):\n        yield self.pool\n\n    def build(self):\n        return [Depends(self._session)]\n",
        ),
        (
            "not-injected",
            "    def _gate(self) -> None:\n        pass\n\n    def build(self):\n        return [self._gate()]\n",
        ),
        ("attribute-not-method", "    def build(self):\n        return [Depends(self.gate)]\n"),
        (
            "sync-orm-query",
            "    def _user(self):\n        return self.session.query(self.model).first()\n\n    def build(self):\n        return [Depends(self._user)]\n",
        ),
        (
            "blocking-helper",
            "    def _gate(self):\n        return self._io()\n\n    def _io(self):\n        return open(self.path)\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        ),
        (
            "called-directly",
            "    def _gate(self) -> int:\n        return 1\n\n    def build(self):\n        return [Depends(self._gate), self._gate() + 1]\n",
        ),
        (
            "passed-as-callback",
            "    def _gate(self) -> int:\n        return 1\n\n    def build(self):\n        return [Depends(self._gate), map(self._gate, [])]\n",
        ),
        (
            "called-in-lambda",
            "    def _gate(self) -> int:\n        return 1\n\n    async def build(self):\n        return [Depends(self._gate), lambda: self._gate()]\n",
        ),
        (
            "called-in-generator-expression",
            "    def _gate(self) -> int:\n        return 1\n\n    async def build(self):\n        return [Depends(self._gate), sum(self._gate() for _ in self.rows)]\n",
        ),
        (
            "returns-an-awaitable",
            "    def _gate(self):\n        return self.load()\n\n    async def build(self):\n        await self._gate()\n        return [Depends(self._gate)]\n",
        ),
        (
            "called-in-nested-sync-function",
            "    def _gate(self):\n        return 1\n\n    async def build(self):\n        def inner(x=self._gate()):\n            return self._gate()\n        return [Depends(self._gate)]\n",
        ),
        (
            "called-in-security-scopes",
            "    def _scopes(self):\n        return []\n\n    def build(self):\n        return [Depends(self._scopes), Security(self.gate, scopes=self._scopes())]\n",
        ),
        (
            "checks-a-path",
            "    def _gate(self) -> bool:\n        return self.path.exists()\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        ),
        (
            "fetches-signing-keys",
            "    def _key(self, token: str):\n        return self.jwks.get_signing_key_from_jwt(token)\n\n    def build(self):\n        return [Depends(self._key)]\n",
        ),
        (
            "property",
            "    @property\n    def _dep(self):\n        return self.x\n\n    def build(self):\n        return [Depends(self._dep)]\n",
        ),
        (
            "nested-class-self",
            "    def _gate(self) -> None:\n        pass\n\n    class Inner:\n        def build(self):\n            return [Depends(self._gate)]\n",
        ),
    ]:
        with subtests.test(case):
            assert _check(body) == []


def test_reports_a_dependency_that_only_async_handlers_also_call() -> None:
    body = (
        "    def _service(self) -> Service:\n        return self.service\n\n"
        "    def build(self) -> APIRouter:\n        router = APIRouter(dependencies=[Depends(self._service)])\n\n"
        "        @router.get('/')\n        async def read() -> str:\n"
        "            return await self._service().read_name()\n\n        return router\n"
    )
    [finding] = _check(body)
    assert finding.line == 4
    assert finding.message.endswith("declare it `async def` and await its direct calls.")


@pytest.mark.parametrize(
    ("import_line", "blocking_call"),
    [
        ("from time import sleep as wait", "wait(1)"),
        ("import pathlib as filesystem", "filesystem.Path(self.path).exists()"),
    ],
    ids=["imported-function", "imported-module"],
)
def test_ignores_blocking_import_aliases_in_a_helper(import_line: str, blocking_call: str) -> None:
    source = (
        f"{import_line}\n{_HEAD}"
        "    def _gate(self) -> None:\n"
        "        self._check_ready()\n\n"
        "    def _check_ready(self) -> None:\n"
        f"        {blocking_call}\n\n"
        "    def build(self):\n"
        "        return [Depends(self._gate)]\n"
    )
    assert PreferAsyncDependencyMethod().check(Path("app/routes.py"), source) == []


def test_ignores_module_functions_and_tests() -> None:
    source = "from fastapi import Depends\n\ndef gate() -> None:\n    pass\n\nDEPENDENCIES = [Depends(gate)]\n"
    assert PreferAsyncDependencyMethod().check(Path("app/routes.py"), source) == []
    body = "    def _gate(self) -> None:\n        pass\n\n    def build(self):\n        return [Depends(self._gate)]\n"
    assert _check(body, path="tests/test_routes.py") == []


def test_reports_marker_spelled_with_compatibility_characters() -> None:
    source = (
        "from fastapi import \uff24epends\n\nclass Routes:\n"
        "    def _gate(self) -> None:\n        pass\n\n"
        "    def build(self):\n        return [\uff24epends(self._gate)]\n"
    )
    [finding] = PreferAsyncDependencyMethod().check(Path("app/routes.py"), source)
    assert finding.line == 4
