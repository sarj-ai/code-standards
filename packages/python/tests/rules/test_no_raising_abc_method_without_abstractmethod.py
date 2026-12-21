from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import AutofixPolicy, Diagnostic, RuleCategory, Severity
from sarj_python_lint.rules import DEFAULT_REGISTRY
from sarj_python_lint.rules.no_raising_abc_method_without_abstractmethod import (
    NoRaisingAbcMethodWithoutAbstractmethod,
)


def _analyze(tmp_path: Path, rel_path: str, source: str) -> list[Diagnostic]:
    target = tmp_path / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze(["no-raising-abc-method-without-abstractmethod"], [target])


def test_documented_examples() -> None:
    verify_native_rule(NoRaisingAbcMethodWithoutAbstractmethod, analyze)


def test_error_without_autofix_is_enabled_by_default() -> None:
    rule = DEFAULT_REGISTRY["no-raising-abc-method-without-abstractmethod"]
    assert rule is NoRaisingAbcMethodWithoutAbstractmethod
    assert rule.documentation is not None
    assert rule.documentation.default_level is Severity.ERROR
    assert rule.documentation.autofix is AutofixPolicy.NONE
    assert rule.documentation.category is RuleCategory.ARCHITECTURE


@pytest.mark.parametrize(
    ("source", "expected_line", "expected_symbol"),
    [
        (
            "import abc\n\nclass Port(abc.ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
            4,
            "Port.fetch",
        ),
        (
            "from abc import ABC\n\nclass Port(ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError('subclass') from None\n",
            4,
            "Port.fetch",
        ),
        (
            "from abc import ABC\n\nclass Port(ABC):\n    async def fetch(self) -> str:\n        '''Doc.'''\n        raise NotImplementedError('subclass')\n",
            4,
            "Port.fetch",
        ),
        (
            "from abc import ABCMeta\n\nclass Port(metaclass=ABCMeta):\n    @property\n    def ready(self) -> bool:\n        raise NotImplementedError\n",
            5,
            "Port.ready",
        ),
        (
            "from abc import ABC as AbstractBase\n\nclass Port(AbstractBase):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
            4,
            "Port.fetch",
        ),
        (
            "import abc\n\nclass Port(metaclass=abc.ABCMeta):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
            4,
            "Port.fetch",
        ),
        (
            "from abc import ABC\nfrom typing import Generic, TypeVar\n\nT = TypeVar('T')\n\nclass Port(ABC, Generic[T]):\n    def fetch(self) -> T:\n        raise NotImplementedError\n",
            7,
            "Port.fetch",
        ),
        (
            "from abc import ABC\n\ndef abstractmethod(fn):\n    return fn\n\nclass Port(ABC):\n    @abstractmethod\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
            8,
            "Port.fetch",
        ),
        (
            "import builtins\nfrom abc import ABC\n\nclass Port(ABC):\n    def fetch(self) -> str:\n        raise builtins.NotImplementedError('missing')\n",
            5,
            "Port.fetch",
        ),
        (
            "from abc import ABC\n\nclass BasePort[T](ABC):\n    pass\n\nclass SubPort(BasePort[str]):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
            7,
            "SubPort.fetch",
        ),
    ],
    ids=[
        "abc-bare-raise",
        "abc-raise-from-none",
        "abc-docstring-and-call-raise",
        "abcmeta-property-raise",
        "aliased-abc-base",
        "qualified-abcmeta",
        "generic-abc-base",
        "shadowed-module-abstractmethod",
        "qualified-builtins-not-implemented-error",
        "same-file-abc-subclass",
    ],
)
def test_reports_raising_abc_stub_without_abstractmethod(
    tmp_path: Path,
    source: str,
    expected_line: int,
    expected_symbol: str,
) -> None:
    [finding] = _analyze(tmp_path, "app/ports/port.py", source)
    assert (finding.line, finding.code, finding.severity) == (expected_line, "SARJ759", Severity.ERROR)
    assert expected_symbol in finding.message


@pytest.mark.parametrize(
    ("rel_path", "source"),
    [
        (
            "app/ports/port.py",
            "from abc import ABC, abstractmethod\n\nclass Port(ABC):\n    @abstractmethod\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\nfrom typing import overload\n\nclass Port(ABC):\n    @overload\n    def fetch(self, key: str) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    def __repr__(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    def fetch(self) -> str:\n        return 'default'\n",
        ),
        (
            "app/ports/port.py",
            "class PlainBase:\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass NotImplementedError(Exception): pass\n\nclass Port(ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC, abstractmethod as abstract\n\nclass Port(ABC):\n    @classmethod\n    @abstract\n    def build(cls) -> 'Port':\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    def fetch(self) -> str:  # sarj-noqa: SARJ759\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    @property  # sarj-noqa: SARJ759\n    def ready(self) -> bool:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\nfrom typing import overload\n\nclass Port(ABC):\n    @overload\n    def fetch(self, key: int) -> int:\n        raise NotImplementedError\n\n    def overload(self) -> bool:\n        return True\n",
        ),
        (
            "app/ports/port.py",
            "import abc\n\nclass Port(abc.ABC):\n    @abc.abstractmethod\n    def fetch(self) -> str:\n        raise NotImplementedError\n\ndef helper(abc: str, abstractmethod: bool) -> tuple[str, bool]:\n    return abc, abstractmethod\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\ndef make_port() -> type:\n    from abc import abstractmethod\n\n    class LocalPort(ABC):\n        @abstractmethod\n        def fetch(self) -> str:\n            raise NotImplementedError\n\n    return LocalPort\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\nfrom typing import Protocol\n\nclass Port(Protocol, ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\nfrom typing import final\n\nclass Port(ABC):\n    @final\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\nfrom typing_extensions import overload\n\nclass Port(ABC):\n    @overload\n    def fetch(self, key: str) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    def fetch(self, cause: Exception) -> str:\n        raise NotImplementedError from cause\n",
        ),
        (
            "app/ports/port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    class Inner:\n        def fetch(self) -> str:\n            raise NotImplementedError\n",
        ),
        (
            "app/fakes/store.py",
            "from abc import ABC\n\nclass FakePort(ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
        (
            "app/tests/test_port.py",
            "from abc import ABC\n\nclass Port(ABC):\n    def fetch(self) -> str:\n        raise NotImplementedError\n",
        ),
    ],
    ids=[
        "decorated-with-abstractmethod",
        "decorated-with-overload",
        "dunder-method",
        "concrete-default-method",
        "non-abc-base-class",
        "shadowed-not-implemented-error",
        "classmethod-aliased-abstractmethod",
        "suppressed-with-sarj-noqa",
        "suppressed-on-decorator-line",
        "method-named-overload-does-not-break-decorator",
        "param-named-abc-or-abstractmethod-does-not-break-decorator",
        "local-abc-with-local-abstractmethod-import",
        "protocol-and-abc-dual-base-delegated-to-protocol-rule",
        "decorated-with-final",
        "typing-extensions-overload",
        "raise-with-explicit-exception-cause",
        "nested-non-abc-class-inside-abc",
        "test-support-path-excluded",
        "test-file-excluded",
    ],
)
def test_allows_valid_abc_methods_and_excluded_contexts(tmp_path: Path, rel_path: str, source: str) -> None:
    assert _analyze(tmp_path, rel_path, source) == []
