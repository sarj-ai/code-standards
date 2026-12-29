from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_forwarding_service import NoForwardingService


_STORE = """\
from abc import ABC, abstractmethod


class CouponStore(ABC):
    @abstractmethod
    async def add(self, code: str) -> None: ...

    @abstractmethod
    async def list_all(self) -> list[str]: ...
"""
_IMPORTS = """\
from abc import ABC, abstractmethod
import dataclasses
from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Protocol, final, override

if TYPE_CHECKING:
    from redis.asyncio import Redis
    from shop.ports import CouponPort
    from shop.store import CouponStore
"""
_INIT = "    def __init__(self, store: CouponStore) -> None:\n        self._store = store\n"
_ADD = "    async def add(self, code: str) -> None:\n        await self._store.add(code)\n"
_LIST = "    async def list_all(self) -> list[str]:\n        return await self._store.list_all()\n"
_CONTRACT = """\
class Contract(ABC):
    @abstractmethod
    async def add(self, code: str) -> None: ...
"""


def _service(*members: str, head: str = "class CouponService:\n") -> str:
    return head + "".join(members)


_FORWARDING = _service(_INIT, _ADD, _LIST)


def _findings(root: Path, service: str, **modules: str) -> list[str]:
    package = root / "shop"
    package.mkdir()
    (root / "pyproject.toml").write_text('[project]\nname = "shop"\nversion = "0.1.0"\n')
    sources = {
        "__init__": "",
        "store": _STORE,
        "ports": "class CouponPort: ...\n",
        "service": _IMPORTS + service,
        **modules,
    }
    for name, source in sources.items():
        path = package / f"{name}.py"
        path.parent.mkdir(exist_ok=True)
        path.write_text(source)
    found = analyze([NoForwardingService.id], sorted(package.rglob("*.py")))
    assert all((finding.code, finding.severity) == ("SARJ831", Severity.WARNING) for finding in found)
    return [finding.message for finding in found]


def test_documented_examples() -> None:
    verify_native_rule(NoForwardingService, analyze)


def test_message_names_the_class_the_field_and_the_collaborator(tmp_path: Path) -> None:
    assert _findings(tmp_path, _FORWARDING) == [
        (
            "Every method of `CouponService` only calls the same method on `self._store`; give its callers the "
            "`CouponStore` directly and delete this class."
        )
    ]


@pytest.mark.parametrize(
    "service",
    [
        pytest.param(_CONTRACT + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n"), id="own-abstract-contract"),
        pytest.param(
            "class Contract(Protocol):\n    async def add(self, code: str) -> None: ...\n"
            + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n"),
            id="own-protocol",
        ),
        pytest.param(
            "@final\n" + _service('    """Coupons."""\n', _INIT, "    @override\n" + _ADD, _LIST),
            id="final-and-override",
        ),
        pytest.param(
            _service(
                "    store: CouponStore\n",
                _ADD.replace("_store", "store"),
                _LIST.replace("_store", "store"),
                head="@dataclass(frozen=True, slots=True)\nclass S:\n",
            ),
            id="dataclass",
        ),
        pytest.param(
            _service(
                "    store: CouponStore\n",
                _ADD.replace("_store", "store"),
                _LIST.replace("_store", "store"),
                head="@dataclasses.dataclass\nclass S:\n",
            ),
            id="qualified-dataclass",
        ),
        pytest.param(
            _service(
                _INIT.replace("self, store", "self, *, store").replace("self._store =", "self._store: CouponStore ="),
                "    async def add(self, code: str, *, note: str | None = None) -> None:\n"
                '        """Add a coupon."""\n'
                "        return await self._store.add(code, note=note)\n",
                _LIST,
            ),
            id="keywords-and-none-default",
        ),
        pytest.param(
            _service(
                _INIT,
                "    def add(self, code, amount):\n        return self._store.add(code=code, amount=amount)\n",
                "    def list_all(self):\n        return self._store.list_all()\n",
            ),
            id="plain-functions",
        ),
    ],
)
def test_reports_a_class_that_only_forwards(tmp_path: Path, service: str) -> None:
    assert len(_findings(tmp_path, service)) == 1


@pytest.mark.parametrize(
    "service",
    [
        pytest.param(_service(_INIT, _LIST), id="one-method"),
        pytest.param(_FORWARDING.replace("add(code)", "add(code.strip())"), id="changes-an-argument"),
        pytest.param(_FORWARDING.replace("_store.add(", "_store.insert("), id="renames"),
        pytest.param(
            _FORWARDING.replace("return await self._store.list_all()", "return sorted(await self._store.list_all())"),
            id="changes-the-result",
        ),
        pytest.param(
            _FORWARDING.replace("        await self._store.add", "        print(code)\n        await self._store.add"),
            id="extra-statement",
        ),
        pytest.param(
            _FORWARDING.replace("        await self._store.add", "        if code:\n            await self._store.add"),
            id="guard",
        ),
        pytest.param(
            _FORWARDING.replace("return await self._store.list_all()", "return self._store.list_all()"),
            id="async-over-sync",
        ),
        pytest.param(_FORWARDING.replace("code: str)", 'code: str = "WELCOME")'), id="own-default"),
        pytest.param(_FORWARDING.replace("code: str)", "code: str, note: str)"), id="drops-an-argument"),
        pytest.param(
            _FORWARDING.replace("code: str)", "code: str, note: str)").replace("add(code)", "add(note, code)"),
            id="swaps-arguments",
        ),
        pytest.param(
            _FORWARDING.replace("code: str)", "code: str, note: str)").replace(
                "add(code)", "add(code=note, note=code)"
            ),
            id="swaps-keywords",
        ),
        pytest.param(
            _FORWARDING.replace("code: str)", "*code: str)").replace("add(code)", "add(*code)"), id="variadic"
        ),
        pytest.param(
            _FORWARDING + "    @property\n    def size(self) -> int:\n        return self._store.size\n", id="property"
        ),
        pytest.param(_service(_INIT, "    @cache\n" + _ADD, _LIST), id="decorated-method"),
        pytest.param(
            _FORWARDING + "    async def _load(self) -> list[str]:\n        return await self._store._load()\n",
            id="private-method",
        ),
        pytest.param(
            _FORWARDING + "    async def __aenter__(self) -> None:\n        await self._store.__aenter__()\n",
            id="context-manager",
        ),
        pytest.param(_service("    limit = 5\n", _INIT, _ADD, _LIST), id="class-state"),
        pytest.param("@cache\n" + _FORWARDING, id="decorated-class"),
        pytest.param(
            _FORWARDING.replace("store: CouponStore)", "store: CouponStore, audit: CouponPort)").replace(
                "self._store = store", "self._store = store\n        self._audit = audit"
            ),
            id="second-collaborator",
        ),
        pytest.param(
            _FORWARDING.replace("self._store = store", "self._store = store.copy()"), id="constructor-derives"
        ),
        pytest.param(_FORWARDING.replace("store: CouponStore)", "store)"), id="unknown-collaborator"),
        pytest.param(_FORWARDING.replace("store: CouponStore)", "store: Redis)"), id="library-client"),
        pytest.param(_FORWARDING.replace("store: CouponStore)", "store: dict[str, str])"), id="container"),
        pytest.param(_service(_INIT, _ADD, _LIST, head="class S(CouponStore):\n"), id="decorator-of-the-collaborator"),
        pytest.param(
            _CONTRACT
            + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n").replace(
                "store: CouponStore", "store: Contract"
            ),
            id="decorator-of-a-local-contract",
        ),
        pytest.param(_service(_INIT, _ADD, _LIST, head="class S(CouponPort):\n"), id="imported-port"),
        pytest.param(
            _CONTRACT
            + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n")
            + "class Other(Contract):\n    async def add(self, code: str) -> None:\n        raise ValueError(code)\n",
            id="contract-with-two-implementations",
        ),
        pytest.param(
            _CONTRACT
            + "    def label(self) -> str:\n        return type(self).__name__\n"
            + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n"),
            id="base-with-behavior",
        ),
        pytest.param(
            _FORWARDING
            + "class Checked(CouponService):\n    async def add(self, code: str) -> None:\n        raise ValueError(code)\n",
            id="production-subclass",
        ),
        pytest.param(
            _FORWARDING.replace(
                "class CouponService:", "class CouponService:  # sarj-noqa: SARJ831 -- Public API of the package."
            ),
            id="suppressed",
        ),
    ],
)
def test_ignores_a_class_that_does_more(tmp_path: Path, service: str) -> None:
    assert _findings(tmp_path, service) == []


def test_ignores_a_contract_that_another_module_implements(tmp_path: Path) -> None:
    service = _CONTRACT + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n")
    other = "from shop.service import Contract\n\n\nclass Remote(Contract):\n    async def add(self, code: str) -> None: ...\n"

    assert _findings(tmp_path, service, remote=other) == []


def test_a_test_double_does_not_hide_the_class(tmp_path: Path) -> None:
    service = _CONTRACT + _service(_INIT, _ADD, _LIST, head="class S(Contract):\n")
    double = "from shop.service import Contract\n\n\nclass Fake(Contract):\n    async def add(self, code: str) -> None: ...\n"

    assert len(_findings(tmp_path, service, **{"tests/fakes": double})) == 1


def test_ignores_test_modules(tmp_path: Path) -> None:
    assert _findings(tmp_path, "", **{"tests/test_service": _IMPORTS + _FORWARDING}) == []
