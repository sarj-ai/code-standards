from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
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


def test_documented_examples() -> None:
    verify_native_rule(NoDuplicateProtocol, analyze)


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
