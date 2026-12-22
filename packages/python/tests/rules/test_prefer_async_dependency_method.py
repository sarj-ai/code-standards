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


@pytest.mark.parametrize(
    "body",
    [
        "    async def _gate(self) -> None:\n        pass\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        "    def _gate(self) -> None:\n        time.sleep(1)\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        "    def _gate(self) -> str:\n        return open(self.path).read()\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        "    def _session(self):\n        yield self.pool\n\n    def build(self):\n        return [Depends(self._session)]\n",
        "    def _gate(self) -> None:\n        pass\n\n    def build(self):\n        return [self._gate()]\n",
        "    def build(self):\n        return [Depends(self.gate)]\n",
        "    def _user(self):\n        return self.session.query(self.model).first()\n\n    def build(self):\n        return [Depends(self._user)]\n",
        "    def _gate(self):\n        return self._io()\n\n    def _io(self):\n        return open(self.path)\n\n    def build(self):\n        return [Depends(self._gate)]\n",
        "    def _gate(self) -> int:\n        return 1\n\n    def build(self):\n        return [Depends(self._gate), self._gate() + 1]\n",
        "    @property\n    def _dep(self):\n        return self.x\n\n    def build(self):\n        return [Depends(self._dep)]\n",
        "    def _gate(self) -> None:\n        pass\n\n    class Inner:\n        def build(self):\n            return [Depends(self._gate)]\n",
    ],
    ids=[
        "async",
        "sleeps",
        "reads-file",
        "generator",
        "not-injected",
        "attribute-not-method",
        "sync-orm-query",
        "blocking-helper",
        "called-directly",
        "property",
        "nested-class-self",
    ],
)
def test_ignores_look_alikes(body: str) -> None:
    assert _check(body) == []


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
