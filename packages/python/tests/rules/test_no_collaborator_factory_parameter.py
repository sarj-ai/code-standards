from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_collaborator_factory_parameter import NoCollaboratorFactoryParameter


def test_documented_examples() -> None:
    verify_native_rule(NoCollaboratorFactoryParameter, analyze)


_CLASS = "from collections.abc import Callable\nfrom datetime import datetime\nimport typing\n\n\nclass Service:\n"


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("    def __init__(self, room_factory: Callable[[], Room]):\n        self.room = room_factory()\n", 1),
        ("    def __init__(self, store_cls: type[Store]):\n        self.store = store_cls()\n", 1),
        (
            (
                "    def __init__(self, sts: typing.Callable[[], Context[Sts]]):\n        self._sts = sts\n"
                "    async def refresh(self):\n        async with self._sts() as client:\n            return await client.get()\n"
            ),
            1,
        ),
        (
            (
                "    def __init__(self, factory: Callable[[], Client]):\n        self.factory: Callable[[], Client] = factory\n"
                "    async def check(self):\n        async with timeout(1), self.factory() as client:\n            return await client.get()\n"
            ),
            1,
        ),
        ("    def __init__(self, clock: Callable[[], datetime]):\n        self.started = clock()\n", 0),
        ("    def __init__(self, sleep: Callable[[], Awaitable[None]]):\n        self.sleep = sleep\n", 0),
        ("    def __init__(self, factory: Callable[[int], Room]):\n        self.room = factory(1)\n", 1),
        (
            "    def __init__(self, session, room, factory: Callable[[S, R], Audio]):\n        self.audio = factory(session, room=room)\n",
            1,
        ),
        ("    def __init__(self, factory: Callable[[S], Audio]):\n        self.audio = factory(self)\n", 0),
        (
            "    def __init__(self, session, factory: Callable[[S], Audio]):\n        bound = session.bind()\n        self.audio = factory(bound)\n",
            0,
        ),
        (
            (
                "    def __init__(self, factory: Callable[[], Room]):\n        self.factory = factory\n"
                "    def room(self):\n        return self.factory()\n"
            ),
            0,
        ),
        (
            "    def __init__(self, factory: Callable[[], Room]):\n        self.rooms = [factory() for _ in range(2)]\n",
            0,
        ),
        (
            "    def __init__(self, factory: Callable[[], Room]):\n        self.room = factory()\n        self.factory = factory\n",
            0,
        ),
    ],
)
def test_factory_parameters(body: str, count: int) -> None:
    findings = NoCollaboratorFactoryParameter().check(Path("app/service.py"), _CLASS + body)
    assert [item.severity for item in findings] == [Severity.ERROR] * count


def test_skips_tests() -> None:
    source = _CLASS + "    def __init__(self, room_factory: Callable[[], Room]):\n        self.room = room_factory()\n"
    assert NoCollaboratorFactoryParameter().check(Path("tests/test_service.py"), source) == []


def test_resolves_type_checking_imports() -> None:
    source = (
        "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from collections.abc import Callable\n"
        "class Fixture:\n    def __init__(self, *, room_factory: Callable[[], Room]) -> None:\n        self.room = room_factory()\n"
    )
    assert len(NoCollaboratorFactoryParameter().check(Path("app/fixture.py"), source)) == 1


@pytest.mark.parametrize(
    ("declaration", "product", "expected"),
    [
        ("from contextlib import AbstractAsyncContextManager as Scope", "Scope[None]", 0),
        ("from contextlib import AbstractAsyncContextManager as Scope", "Scope[None, bool]", 0),
        ("from contextlib import AbstractAsyncContextManager as Scope", "Scope[Client]", 1),
        ("from provider import AbstractAsyncContextManager as Scope", "Scope[None]", 1),
    ],
)
def test_context_factory_requires_a_yielded_collaborator(declaration: str, product: str, expected: int) -> None:
    source = (
        f"{declaration}\n"
        + _CLASS
        + f"    def __init__(self, scope: Callable[[], {product}]):\n        self.scope = scope\n"
        "    async def lifespan(self):\n        async with self.scope():\n            yield\n"
    )
    assert len(NoCollaboratorFactoryParameter().check(Path("app/service.py"), source)) == expected


def test_context_factory_constructed_once_is_still_reported() -> None:
    source = (
        "from typing import ContextManager\n"
        + _CLASS
        + "    def __init__(self, scope: Callable[[], ContextManager[None]]):\n        self.scope = scope()\n"
    )
    assert len(NoCollaboratorFactoryParameter().check(Path("app/service.py"), source)) == 1


def test_sync_context_factory_can_provide_a_scope() -> None:
    source = (
        "from typing import ContextManager\n"
        + _CLASS
        + "    def __init__(self, scope: Callable[[], ContextManager[None]]):\n        self.scope = scope\n"
        "    def lifespan(self):\n        with self.scope():\n            yield\n"
    )
    assert NoCollaboratorFactoryParameter().check(Path("app/service.py"), source) == []
