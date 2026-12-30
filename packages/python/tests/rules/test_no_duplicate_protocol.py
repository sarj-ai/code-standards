from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_duplicate_protocol import NoDuplicateProtocol


_TOKEN_SOURCE = """\
from typing import Protocol

from google.auth.transport.requests import Request


class _TokenSource(Protocol):
    @property
    def valid(self) -> bool: ...

    @property
    def token(self) -> str | None: ...

    def refresh(self, request: Request) -> None: ...
"""
_EVENTS = """\
from collections.abc import Callable
from typing import Literal, Protocol

from app.events import StateChanged


class _StateEvents(Protocol):
    def on(
        self, event: Literal["state_changed"], callback: Callable[[StateChanged], None]
    ) -> Callable[[StateChanged], None]: ...

    def off(self, event: Literal["state_changed"], callback: Callable[[StateChanged], None]) -> None: ...
"""
_RECORD = """\
from typing import Protocol


class _SessionOptions(Protocol):
    intra_threads: int
    inter_threads: int

    def add_entry(self, key: str, value: str, /) -> None: ...
"""
_SINGLE = "from typing import Protocol\n\n\nclass _Closeable(Protocol):\n    async def aclose(self) -> None: ...\n"
_LIBRARY_TYPE = """\
from google.auth.credentials import Credentials


def bearer(credentials: Credentials) -> str:
    return f"Bearer {credentials.token}"
"""


def _project(root: Path, copy: str, original: str = _TOKEN_SOURCE) -> list[str]:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/events.py": "class StateChanged:\n    pass\n",
        "app/logs.py": original,
        "app/models.py": copy,
    }
    paths: list[Path] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(item.path.relative_to(root).as_posix() for item in analyze([NoDuplicateProtocol.id], paths))


@pytest.mark.parametrize(
    ("original", "copy"),
    [
        (_TOKEN_SOURCE, _TOKEN_SOURCE),
        (_TOKEN_SOURCE, _TOKEN_SOURCE.replace("request: Request)", "request: Request, /)")),
        (_TOKEN_SOURCE, _TOKEN_SOURCE.replace("(Protocol):\n", '(Protocol):\n    """Mints a bearer token."""\n\n')),
        (
            _EVENTS,
            _EVENTS.replace(
                "callback: Callable[[StateChanged], None]\n", "callback: Callable[[StateChanged], None], /\n"
            ),
        ),
        (
            _EVENTS,
            _EVENTS.replace(
                "from typing import Literal, Protocol", "import typing\nfrom typing import Literal"
            ).replace("(Protocol)", "(typing.Protocol)"),
        ),
    ],
    ids=["identical", "positional-only-marker", "docstring", "overload-pair", "qualified-base"],
)
def test_reports_a_protocol_repeated_in_another_module(tmp_path: Path, original: str, copy: str) -> None:
    assert _project(tmp_path, copy, original) == ["app/models.py"]


@pytest.mark.parametrize(
    "copy",
    [
        _TOKEN_SOURCE.replace("    @property\n    def token(self) -> str | None: ...\n\n", ""),
        _TOKEN_SOURCE.replace("def valid(self) -> bool", "def valid(self) -> int"),
        _TOKEN_SOURCE.replace("_TokenSource", "_Credentials"),
        _TOKEN_SOURCE.replace("(Protocol)", "(_Base, Protocol)").replace(
            "class _Token", "class _Base(Protocol):\n    def ping(self) -> None: ...\n\n\nclass _Token"
        ),
        _TOKEN_SOURCE.replace(
            "refresh(self, request: Request) -> None: ...",
            "refresh(self, request: Request) -> None:\n        request()",
        ),
        _LIBRARY_TYPE,
    ],
    ids=["missing-member", "annotation-differs", "name-differs", "base-differs", "concrete-body", "library-type"],
)
def test_keeps_protocols_that_are_not_copies(tmp_path: Path, copy: str) -> None:
    assert _project(tmp_path, copy) == []


@pytest.mark.parametrize("source", [_SINGLE, _RECORD], ids=["single-member", "record-fields"])
def test_leaves_single_members_and_records_alone(tmp_path: Path, source: str) -> None:
    assert _project(tmp_path, source, source) == []


_PARTS = """\
from typing import Protocol, runtime_checkable

from app.orders import Order, OrderId, Refund


class _OrderReads(Protocol):
    async def find(self, order_id: OrderId, /) -> Order | None: ...


class _RefundReads(Protocol):
    async def refund(self, order_id: OrderId) -> Refund: ...


class OrderApi(Protocol):
    async def find(self, order_id: OrderId) -> Order | None: ...

    async def refund(self, order_id: OrderId) -> Refund: ...

    async def cancel(self, order_id: OrderId) -> None: ...
"""


def _module(root: Path, source: str, name: str = "app/orders_api.py") -> list[tuple[str, Severity]]:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return [(item.message.split(";")[0], item.severity) for item in analyze([NoDuplicateProtocol.id], [path])]


def _protocols(*bodies: str) -> str:
    header = "from typing import Protocol\n\nfrom app.keys import Key\n"
    return header + "".join(
        f"\n\nclass P{position}(Protocol):\n" + "".join(f"    {line}\n" for line in body.splitlines())
        for position, body in enumerate(bodies)
    )


def test_warns_once_on_a_protocol_that_repeats_others_in_its_module(tmp_path: Path) -> None:
    assert _module(tmp_path, _PARTS) == [
        ("`OrderApi` declares every member of `_OrderReads` and `_RefundReads` again", Severity.WARNING)
    ]


@pytest.mark.parametrize(
    ("bodies", "expected"),
    [
        (
            ("@property\ndef key(self) -> Key | None: ...", "@property\ndef key(self) -> Key | None: ..."),
            ["`P1` declares every member of `P0` again"],
        ),
        (
            ("def write(self, data: bytes) -> None: ...", "def write(self, data: bytes) -> None: ...\nname: str"),
            ["`P1` declares every member of `P0` again"],
        ),
        (
            (
                "def open(self) -> None: ...\ndef close(self) -> None: ...\ndef read(self) -> bytes: ...",
                "def open(self) -> None: ...\ndef close(self) -> None: ...",
            ),
            ["`P0` declares every member of `P1` again"],
        ),
        (
            (
                "def get(self) -> Key: ...",
                "def get(self) -> Key: ...\ndef put(self, key: Key) -> None: ...",
                "def get(self) -> Key: ...\ndef put(self, key: Key) -> None: ...\ndef drop(self) -> None: ...",
            ),
            ["`P1` declares every member of `P0` again", "`P2` declares every member of `P1` again"],
        ),
    ],
    ids=["same-members", "extra-field", "wider-comes-first", "names-only-the-widest-part"],
)
def test_warns_whatever_the_two_protocols_are_called(
    tmp_path: Path, bodies: tuple[str, ...], expected: list[str]
) -> None:
    assert [message for message, _severity in _module(tmp_path, _protocols(*bodies))] == expected


@pytest.mark.parametrize(
    "source",
    [
        _PARTS.replace("class OrderApi(Protocol)", "class OrderApi(_OrderReads, _RefundReads, Protocol)"),
        _PARTS.replace("find(self, order_id: OrderId, /)", "find(self, order_id: str, /)").replace(
            "-> Refund: ...\n\n\n", "-> object: ...\n\n\n"
        ),
        _PARTS.replace("import Protocol, runtime_checkable", "import runtime_checkable").replace(
            "from app.orders", "from app.ports import Protocol\nfrom app.orders"
        ),
        _protocols(
            "def close(self) -> None: ...", "def close(self) -> None: ...\ndef read(self, key: Key) -> bytes: ..."
        ),
        _protocols(
            "@property\ndef name(self) -> str: ...", "@property\ndef name(self) -> str: ...\ndef key(self) -> Key: ..."
        ),
        _protocols("def __call__(self, key: Key) -> None: ...", "def __call__(self, key: Key) -> None: ..."),
        _protocols("name: str", "name: str\ndef key(self) -> Key: ..."),
        _protocols(
            "name: str\nkey: Key\ndef load(self) -> Key: ...", "name: str\nkey: Key\ndef load(self) -> Key: ..."
        ),
        _protocols(
            "def get(self) -> Key: ...", "async def get(self) -> Key: ...\ndef put(self, key: Key) -> None: ..."
        ),
        _protocols("pass", "def get(self) -> Key: ..."),
        _PARTS.replace("class OrderApi(Protocol):", "class OrderApi(Protocol):  # sarj-noqa: SARJ737 -- published API"),
    ],
    ids=[
        "inherited",
        "signature-differs",
        "another-protocol-base",
        "one-common-method",
        "one-builtin-property",
        "callbacks",
        "one-field",
        "record-fields",
        "sync-and-async",
        "empty",
        "suppressed",
    ],
)
def test_leaves_separate_protocols_of_one_module_alone(tmp_path: Path, source: str) -> None:
    assert _module(tmp_path, source) == []


def test_ignores_repeated_parts_in_tests(tmp_path: Path) -> None:
    assert _module(tmp_path, _PARTS, "tests/test_orders.py") == []


def test_ignores_copies_in_tests(tmp_path: Path) -> None:
    files = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "app/__init__.py": '"""Application."""\n',
        "app/logs.py": _TOKEN_SOURCE,
        "tests/test_logs.py": _TOKEN_SOURCE,
    }
    for name, source in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(source, encoding="utf-8")
    assert analyze([NoDuplicateProtocol.id], [tmp_path / name for name in files]) == []
