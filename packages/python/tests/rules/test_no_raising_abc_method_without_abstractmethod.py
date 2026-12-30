from pathlib import Path

import pytest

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
        (
            (
                "from abc import ABC\n\n"
                "class Base:\n    pass\n\n"
                "class Namespace:\n"
                "    class Base[T](ABC):\n        pass\n\n"
                "    class Intermediate(Base[bytes]):\n        pass\n\n"
                "    class Port(Intermediate):\n"
                "        def read(self) -> bytes:\n"
                "            raise NotImplementedError\n"
            ),
            14,
            "Port.read",
        ),
        (
            (
                "from abc import ABC\n\n"
                "class Base(ABC):\n    pass\n\n"
                "class Outer:\n"
                "    class Base:\n        pass\n\n"
                "    class Inner:\n"
                "        class Port(Base):\n"
                "            def read(self) -> bytes:\n"
                "                raise NotImplementedError\n"
            ),
            12,
            "Port.read",
        ),
        (
            (
                "from abc import ABC\n\n"
                "class Base(ABC):\n    pass\n\n"
                "class Port(Base):\n"
                "    def read(self) -> bytes:\n"
                "        raise NotImplementedError\n\n"
                "class Base:\n    pass\n"
            ),
            7,
            "Port.read",
        ),
        (
            (
                "from abc import ABC\n\n"
                "if __name__ == '__main__':\n"
                "    class Base(ABC):\n        pass\n"
                "else:\n"
                "    class Base(ABC):\n        pass\n\n"
                "class Port(Base):\n"
                "    def read(self) -> bytes:\n"
                "        raise NotImplementedError\n"
            ),
            11,
            "Port.read",
        ),
        (
            (
                "from abc import ABC\n\n"
                "class Base(ABC):\n    pass\n\n"
                "if __name__ == '__main__':\n"
                "    class Base(ABC):\n        pass\n\n"
                "class Port(Base):\n"
                "    def read(self) -> bytes:\n"
                "        raise NotImplementedError\n"
            ),
            11,
            "Port.read",
        ),
        (
            (
                "from abc import ABC\n\n"
                "class Base(ABC):\n    pass\n\n"
                "if __name__ == '__main__':\n"
                "    class Base:\n        pass\n"
                "else:\n"
                "    class Port(Base):\n"
                "        def read(self) -> bytes:\n"
                "            raise NotImplementedError\n"
            ),
            11,
            "Port.read",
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
        "generic-abc-sibling-and-transitive-subclass",
        "module-abc-visible-through-nested-class",
        "plain-class-after-abc-subclass",
        "both-if-arms-bind-abc",
        "conditional-abc-replaces-abc",
        "plain-class-in-incompatible-if-arm",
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
    "source",
    [
        pytest.param(
            "from abc import ABC\n\n"
            "class Namespace:\n"
            "    class Base(ABC):\n        pass\n\n"
            "class Base:\n    pass\n\n"
            "class Adapter(Base):\n"
            "    def read(self) -> bytes:\n"
            "        raise NotImplementedError('optional operation')\n",
            id="nested-abc-in-another-namespace",
        ),
        pytest.param(
            "from abc import ABC\n\n"
            "class Base(ABC):\n    pass\n\n"
            "class Namespace:\n"
            "    class Base:\n        pass\n\n"
            "    class Adapter(Base):\n"
            "        def read(self) -> bytes:\n"
            "            raise NotImplementedError\n",
            id="plain-class-in-immediate-suite",
        ),
        pytest.param(
            "from abc import ABC\n\n"
            "class Base:\n    pass\n\n"
            "class Adapter(Base):\n"
            "    def read(self) -> bytes:\n"
            "        raise NotImplementedError\n\n"
            "class Base(ABC):\n    pass\n",
            id="abc-after-plain-subclass",
        ),
        pytest.param(
            "from abc import ABC\n\n"
            "class Base(ABC):\n    pass\n\n"
            "Base = object\n\n"
            "class Adapter(Base):\n"
            "    def read(self) -> bytes:\n"
            "        raise NotImplementedError\n",
            id="rebound-abc",
        ),
        pytest.param(
            "from abc import ABC\n\n"
            "class Base:\n    pass\n\n"
            "if __name__ == '__main__':\n"
            "    class Base(ABC):\n        pass\n"
            "else:\n"
            "    class Adapter(Base):\n"
            "        def read(self) -> bytes:\n"
            "            raise NotImplementedError\n",
            id="abc-in-incompatible-if-arm",
        ),
        pytest.param(
            "from abc import ABC\n\n"
            "class Base:\n    pass\n\n"
            "class Base(ABC):\n"
            "    class Adapter(Base):\n"
            "        def read(self) -> bytes:\n"
            "            raise NotImplementedError\n",
            id="unfinished-enclosing-abc",
        ),
    ],
)
def test_allows_stub_when_same_file_abc_name_shadowed(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, "app/ports/port.py", source) == []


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
            (
                "from abc import ABC, abstractmethod\n"
                "from typing import override\n\n"
                "class Port(ABC):\n"
                "    @abstractmethod\n"
                "    def read(self, *, remote: bool) -> str: ...\n\n"
                "class CachePort(Port):\n"
                "    @override\n"
                "    def read(self, *, remote: bool) -> str:\n"
                "        if remote:\n"
                "            raise NotImplementedError('remote mode')\n"
                "        return 'cached'\n"
            ),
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
        "concrete-override-with-unsupported-path",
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


_CONTRACT = """\
from abc import ABC, abstractmethod
from enum import StrEnum

class State(StrEnum):
    UNKNOWN = "unknown"

class Shelf(ABC):
    @abstractmethod
    def items(self) -> list[str]: ...

    def restock(self, _items: list[str], /):
        return None

class StoredShelf(Shelf):
    def items(self) -> list[str]:
        return self.table.read()

    def restock(self, items):
        self.table.insert(items)
"""
_DEFAULT = "    def restock(self, _items: list[str], /):\n        return None\n"
_REPLACEMENT = "\n    def restock(self, items):\n        self.table.insert(items)\n"


@pytest.mark.parametrize(
    "default",
    [
        _DEFAULT,
        "    async def restock(self, _items: list[str]) -> None:\n        '''Put items back.'''\n        return\n",
        "    def restock(self, *, _items: list[str]):\n        return False\n",
        "    def restock(self, _items, _count):\n        return []\n",
        "    def restock(self, _items):\n        return frozenset()\n",
        "    def restock(self, _items):\n        return State.UNKNOWN\n",
    ],
    ids=["none", "async-bare-return", "false", "empty-list", "empty-frozenset", "enum-member"],
)
def test_warns_when_every_implementation_replaces_a_stand_in(tmp_path: Path, default: str) -> None:
    source = _CONTRACT.replace(_DEFAULT, default)
    [finding] = _analyze(tmp_path, "app/shelf.py", source)
    line = source[: source.index("def restock")].count("\n") + 1
    assert (finding.line, finding.code, finding.severity) == (line, "SARJ759", Severity.WARNING)
    assert "Shelf.restock" in finding.message


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("_items: list[str], /", "items: list[str]", id="named-parameter"),
        pytest.param("_items: list[str], /", "", id="hook-without-parameters"),
        pytest.param("_items: list[str], /", "*_items: str", id="variadic"),
        pytest.param("        return None\n", "        return len(_items)\n", id="computed-default"),
        pytest.param("        return None\n", "        return self.DEFAULT\n", id="class-setting"),
        pytest.param("        return None\n", "        return State(_items)\n", id="call-with-arguments"),
        pytest.param("        return None\n", "        log()\n        return None\n", id="does-work"),
        pytest.param("        return None\n", "        pass\n", id="left-to-ruff"),
        pytest.param("restock", "_restock", id="private"),
        pytest.param("    def restock(self, _items", "    @cached\n    def restock(self, _items", id="decorated"),
        pytest.param("    @abstractmethod\n", "", id="no-abstract-method"),
        pytest.param("class StoredShelf(Shelf)", "class StoredShelf", id="no-implementation-here"),
        pytest.param(_REPLACEMENT, "", id="implementation-keeps-the-default"),
        pytest.param("        self.table.insert(items)\n", "        return None\n", id="replacement-does-nothing"),
        pytest.param(
            "        self.table.insert(items)\n",
            "        return super().restock(items)\n",
            id="default-called-by-super",
        ),
        pytest.param(
            "    @abstractmethod\n",
            "    def refill(self):\n        self.restock([])\n\n    @abstractmethod\n",
            id="template-step",
        ),
        pytest.param("class StoredShelf", "Shelf = object\n\nclass StoredShelf", id="rebound-contract"),
        pytest.param("(self, _items", "(  # sarj-noqa: SARJ759\n        self, _items", id="suppressed"),
    ],
)
def test_allows_a_real_default(tmp_path: Path, old: str, new: str) -> None:
    source = _CONTRACT.replace(old, new)
    assert source != _CONTRACT
    assert _analyze(tmp_path, "app/shelf.py", source) == []


def test_allows_a_default_that_another_implementation_keeps(tmp_path: Path) -> None:
    source = _CONTRACT + "\nclass EmptyShelf(Shelf):\n    def items(self) -> list[str]:\n        return []\n"
    assert _analyze(tmp_path, "app/shelf.py", source) == []


def test_ignores_stand_ins_in_test_support(tmp_path: Path) -> None:
    assert _analyze(tmp_path, "app/fakes/shelf.py", _CONTRACT) == []
