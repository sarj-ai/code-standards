from pathlib import Path
import subprocess

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_discarded_validation_result import NoDiscardedValidationResult


_RULE = NoDiscardedValidationResult.id
_PROJECT = "[project]\nname = 'fixture'\nversion = '0.1.0'\n"
_FUNCTION = """\
def _refresh(token: str) -> bool:
    save(token)
    return True


def run() -> None:
    _refresh("a")
"""
_ASYNC = _FUNCTION.replace("def ", "async def ").replace('    _refresh("a")', '    await _refresh("a")')
_METHOD = """\
class Client:
    def _refresh(self, token: str) -> bool:
        self.token = token
        return True

    def run(self) -> None:
        self._refresh("a")
"""
_STATIC = _METHOD.replace("    def _refresh(self, ", "    @staticmethod\n    def _refresh(").replace(
    "self.token = token", "save(token)"
)
_NESTED = """\
def render(lines: list[str]) -> list[str]:
    rows: list[str] = []

    def add_row(line: str) -> int:
        rows.append(line)
        return len(rows)

    for line in lines:
        add_row(line)
    return rows
"""
_INHERITS = "from app.other import Base\n\n\n" + _METHOD.replace("Client:", "Client[T](Base):")
_WARNED = [("No call of `_refresh` reads the value it returns; act on it, or return None", Severity.WARNING)]

pytestmark = pytest.mark.usefixtures("repository")


@pytest.fixture
def repository(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    (tmp_path / "pyproject.toml").write_text(_PROJECT, encoding="utf-8")


def _reported(path: Path) -> list[tuple[str, Severity]]:
    return [(finding.message, finding.severity) for finding in analyze([_RULE], [path])]


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_FUNCTION, id="function"),
        pytest.param(_ASYNC, id="async"),
        pytest.param(_METHOD, id="method"),
        pytest.param(
            _METHOD.replace("def ", "async def ").replace('self._refresh("a")', 'await self._refresh("a")'),
            id="async-method",
        ),
        pytest.param(_STATIC, id="static-method"),
        pytest.param(
            _STATIC.replace("@staticmethod", "@classmethod").replace("_refresh(token", "_refresh(cls, token"),
            id="class-method",
        ),
        pytest.param(_FUNCTION + '    _refresh("b")\n', id="several-calls"),
        pytest.param(_FUNCTION.replace("    save(token)", "    _refresh(token)"), id="recursive-call-also-drops-it"),
        pytest.param(_FUNCTION.replace("return True", "return None if token else True"), id="sometimes-none"),
        pytest.param(
            _FUNCTION.replace("return True", "if token:\n        return None\n    return True"), id="one-return-of-none"
        ),
        pytest.param(_FUNCTION.replace("-> bool", "-> 'bool | None'"), id="quoted-annotation"),
        pytest.param(
            _FUNCTION.replace("save(token)", "def rows():\n        yield token\n    save(rows)"), id="inner-generator"
        ),
        pytest.param(
            _FUNCTION.replace("token: str", "event: Event").replace("bool", "Event").replace("True", "event"),
            id="returns-its-argument",
        ),
        pytest.param(
            "from app.events import Event\n\n\n" + _FUNCTION.replace("bool", "Event"), id="imported-return-type"
        ),
        pytest.param(
            "from abc import ABC\n\n\nclass Base(ABC):\n    pass\n\n\n" + _METHOD.replace("Client:", "Client(Base):"),
            id="base-class-in-the-file",
        ),
        pytest.param(_METHOD.replace("Client:", "Client(object):"), id="object"),
        pytest.param(_FUNCTION.replace("token: str", "*token: str"), id="rest-arguments"),
        pytest.param(
            _FUNCTION.replace("_refresh(token: str)", "_refresh[T](token: T)"),
            id="type-parameter-only-in-the-arguments",
        ),
    ],
)
def test_reports_a_result_no_call_reads(tmp_path: Path, source: str) -> None:
    path = tmp_path / "client.py"
    path.write_text(source, encoding="utf-8")
    assert _reported(path) == _WARNED


@pytest.mark.parametrize(
    ("source", "count"),
    [
        pytest.param(_NESTED, 1, id="calls-drop-it"),
        pytest.param(_NESTED + "\n\ndef show(add_row: Row) -> None:\n    print(add_row)\n", 0, id="same-name-outside"),
        pytest.param(_NESTED.replace("return rows\n", "return sorted(rows, key=add_row)\n"), 0, id="callback"),
        pytest.param(_NESTED.replace("return rows\n", "return [add_row(rows[0])]\n"), 0, id="one-call-reads-it"),
        pytest.param(_NESTED.replace("    def add_row", "    @traced\n    def add_row"), 0, id="decorated"),
        pytest.param(_NESTED.replace("add_row(line: str) -> int", "add_row[T](line: T) -> T"), 0, id="generic"),
        pytest.param(_NESTED.replace("return rows\n", "return locals()\n"), 0, id="locals"),
        pytest.param(
            _NESTED.replace("    return rows\n", "    'last = add_row(line)'\n    return rows\n"), 0, id="string"
        ),
        pytest.param(_NESTED.replace("    for line", "    add_row = quiet\n    for line"), 0, id="rebound"),
        pytest.param(
            _NESTED.replace(
                "    for line",
                "    def swap() -> None:\n        nonlocal add_row\n        add_row = quiet\n\n    for line",
            ),
            0,
            id="rebound-from-inside",
        ),
        pytest.param(
            _NESTED.replace("    def add_row", "    if lines:\n      def add_row").replace(
                "        rows.append(line)\n        return len(rows)", "        return 1"
            ),
            0,
            id="defined-under-a-condition",
        ),
    ],
)
def test_nested_functions(tmp_path: Path, source: str, count: int) -> None:
    path = tmp_path / "invoice.py"
    path.write_text(source, encoding="utf-8")
    assert len(analyze([_RULE], [path])) == count


def test_points_at_the_definition(tmp_path: Path) -> None:
    path = tmp_path / "client.py"
    path.write_text(_STATIC, encoding="utf-8")
    [finding] = analyze([_RULE], [path])
    assert (finding.line, finding.col, finding.fixes) == (3, 5, ())


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_FUNCTION + "    if _refresh('b'):\n        stop()\n", id="one-call-reads-it"),
        pytest.param(_FUNCTION + "    return _refresh('b')\n", id="one-call-returns-it"),
        pytest.param(_FUNCTION + "    _ = _refresh('b')\n", id="one-call-names-it"),
        pytest.param(_FUNCTION + "    lambda: _refresh('b')\n", id="lambda-returns-it"),
        pytest.param(_FUNCTION + "    register(_refresh)\n", id="callback"),
        pytest.param(_FUNCTION + "    register(_refresh('b'))\n", id="argument"),
        pytest.param(_FUNCTION + "    _refresh('b').bit_count()\n", id="attribute-of-the-result"),
        pytest.param(_FUNCTION + "HOOKS = [_refresh]\n", id="in-a-list"),
        pytest.param(_ASYNC + "    asyncio.create_task(_refresh('b'))\n", id="task"),
        pytest.param(_ASYNC + "    await asyncio.gather(_refresh('b'), _refresh('c'))\n", id="gather"),
        pytest.param(_ASYNC + "    _refresh('b')\n", id="coroutine-never-awaited"),
        pytest.param(
            _FUNCTION.replace("bool", "Awaitable[None]")
            .replace("def run", "async def run")
            .replace('    _refresh("a")', '    await _refresh("a")'),
            id="caller-awaits-the-result",
        ),
        pytest.param(
            "from functools import partial\n\n\n" + _FUNCTION + "    partial(_refresh, 'b')\n", id="partial-function"
        ),
        pytest.param(
            "from functools import partial\n\n\n" + _METHOD + "        partial(self._refresh, 'b')\n",
            id="partial-method",
        ),
        pytest.param(_FUNCTION + "    getattr(client, name)()\n", id="getattr"),
        pytest.param(_FUNCTION + "    globals()[name]()\n", id="globals"),
        pytest.param("__all__ = ['_refresh']\n\n\n" + _FUNCTION, id="exported"),
        pytest.param(_FUNCTION + "    patch('app.client._refresh')\n", id="named-in-a-string"),
        pytest.param(_METHOD + "        patch.object(Client, '_refresh')\n", id="method-named-in-a-string"),
        pytest.param(_FUNCTION.replace("    save", "    '''>>> _refresh('a')'''\n    save"), id="doctest"),
        pytest.param(
            _METHOD.replace("        self.t", "        '''>>> c._refresh('a')'''\n        self.t"),
            id="doctest-of-a-method",
        ),
        pytest.param(_FUNCTION.replace('    _refresh("a")', "    pass"), id="never-called"),
        pytest.param(
            _FUNCTION.replace("save(token)", "_refresh(token)").replace('    _refresh("a")', "    pass"),
            id="only-called-by-itself",
        ),
        pytest.param(_FUNCTION.replace("_refresh", "refresh"), id="public"),
        pytest.param(_METHOD.replace("_refresh", "refresh"), id="public-method"),
        pytest.param(_FUNCTION.replace("_refresh", "__refresh"), id="two-underscores"),
        pytest.param(_METHOD.replace("_refresh", "__exit__"), id="dunder"),
        pytest.param(_FUNCTION.replace(" -> bool", ""), id="no-annotation"),
        pytest.param(_FUNCTION.replace("-> bool", "-> None"), id="annotated-none"),
        pytest.param(_FUNCTION.replace("-> bool", "-> 'None'"), id="annotated-quoted-none"),
        pytest.param(_FUNCTION.replace("-> bool", "-> NoReturn"), id="annotated-no-return"),
        pytest.param(_FUNCTION.replace("-> bool", "-> typing.Never"), id="annotated-never"),
        pytest.param(_FUNCTION.replace("return True", "return None"), id="returns-only-none"),
        pytest.param(_FUNCTION.replace("return True", "return"), id="returns-nothing"),
        pytest.param(
            _FUNCTION.replace("return True", "def done():\n        return True\n    save(done)"), id="inner-return"
        ),
        pytest.param(_FUNCTION.replace("save(token)", "yield token"), id="generator"),
        pytest.param("@app.hook\n" + _FUNCTION, id="decorated"),
        pytest.param(_METHOD.replace("    def _refresh", "    @override\n    def _refresh"), id="override"),
        pytest.param(_METHOD.replace("    def _refresh", "    @abstractmethod\n    def _refresh"), id="abstract"),
        pytest.param(_METHOD.replace("Client:", "Client(Protocol):"), id="protocol"),
        pytest.param(_METHOD.replace("Client:", "Client(typing.Protocol[T]):"), id="generic-protocol"),
        pytest.param(
            _METHOD + "\n\nclass Quiet(Client):\n    def _refresh(self, token: str) -> bool:\n        return False\n",
            id="overridden-in-the-file",
        ),
        pytest.param(
            _METHOD + "\n\nclass Loud(Client):\n    def go(self) -> bool:\n        return super()._refresh('b')\n",
            id="read-by-a-subclass",
        ),
        pytest.param(_METHOD + "        self._refresh = quiet\n", id="method-replaced"),
        pytest.param(_FUNCTION + "\n\n_refresh = traced(_refresh)\n", id="rebound"),
        pytest.param(
            _FUNCTION + "\n\ndef swap():\n    global _refresh\n    _refresh = quiet\n", id="rebound-from-a-function"
        ),
        pytest.param(
            "if FAST:\n    def _refresh(token: str) -> bool:\n        return True\nelse:\n"
            "    def _refresh(token: str) -> bool:\n        return False\n\n_refresh('a')\n",
            id="conditional-definitions",
        ),
        pytest.param(
            "try:\n    from fast import refresh as _refresh\nexcept ImportError:\n    pass\n\n\n" + _FUNCTION,
            id="imported-under-the-same-name",
        ),
        pytest.param(
            "@overload\ndef _refresh(token: str) -> bool: ...\n@overload\ndef _refresh(token: int) -> int: ...\n"
            + _FUNCTION,
            id="overloads",
        ),
        pytest.param(
            _FUNCTION.replace("_refresh(token: str) -> bool", "_refresh[T](token: T) -> T"), id="type-parameter"
        ),
        pytest.param(
            _METHOD.replace("Client:", "Client[T]:").replace("-> bool", "-> T"), id="type-parameter-of-the-class"
        ),
        pytest.param(
            _FUNCTION.replace("_refresh(token: str) -> bool", "_refresh[T](token: T) -> 'list[T]'"),
            id="quoted-type-parameter-inside",
        ),
        pytest.param(_METHOD.replace("_refresh", "_repr_html_"), id="hook-named-with-underscores"),
        pytest.param(_METHOD.replace("Client:", "Client(Base):"), id="unknown-base-class"),
        pytest.param(
            "import textual\n\n\nclass Base(textual.Widget):\n    pass\n\n\n"
            + _METHOD.replace("Client:", "Client(Base):"),
            id="unknown-base-of-a-base",
        ),
        pytest.param(
            "class Base:\n    _refresh: Callable[[str], bool]\n\n\n" + _METHOD.replace("Client:", "Client(Base):"),
            id="declared-by-a-base-in-the-file",
        ),
        pytest.param(_METHOD + "        other._refresh('b')\n", id="another-receiver"),
        pytest.param(
            _METHOD + "\n    class Inner:\n        def go(self) -> None:\n            self._refresh('b')\n",
            id="another-class",
        ),
        pytest.param(_FUNCTION + "    client._refresh('b')\n", id="method-of-the-same-name"),
        pytest.param(
            "import pytest\n\n\n"
            + _FUNCTION.replace('    _refresh("a")', '    with pytest.raises(ValueError):\n        _refresh("a")'),
            id="expected-exception",
        ),
        pytest.param(
            _FUNCTION.replace('_refresh("a")', '_refresh("a")  # sarj-noqa: SARJ519 -- best effort'),
            id="accepted-at-the-call",
        ),
        pytest.param(
            _FUNCTION + "    _refresh('b')  # sarj-noqa: SARJ519 -- best effort\n", id="accepted-at-one-of-the-calls"
        ),
        pytest.param(
            _FUNCTION.replace("-> bool:", "-> bool:  # sarj-noqa: SARJ519 -- fixed interface"),
            id="accepted-at-the-definition",
        ),
        pytest.param("# Code generated by a tool. DO NOT EDIT.\n" + _FUNCTION, id="generated"),
    ],
)
def test_silent_when_a_use_may_read_the_result(tmp_path: Path, source: str) -> None:
    path = tmp_path / "client.py"
    path.write_text(source, encoding="utf-8")
    assert _reported(path) == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("app/client.py", _WARNED),
        ("app/test_client.py", []),
        ("tests/client.py", []),
        ("app/conftest.py", []),
        ("app/testing/client.py", []),
    ],
)
def test_leaves_test_helpers_alone(tmp_path: Path, name: str, expected: list[tuple[str, Severity]]) -> None:
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_text(_FUNCTION, encoding="utf-8")
    assert _reported(path) == expected


@pytest.mark.parametrize(
    "use", ["from app.client import _refresh\n\nassert _refresh('b')\n", "patch('app.client._refresh')\n"]
)
def test_a_use_in_a_test_counts(tmp_path: Path, use: str) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "tests").mkdir()
    path = tmp_path / "app" / "client.py"
    path.write_text(_FUNCTION, encoding="utf-8")
    (tmp_path / "tests" / "test_client.py").write_text(use, encoding="utf-8")
    assert _reported(path) == []


def test_a_call_site_finding_is_not_repeated_at_the_definition(tmp_path: Path) -> None:
    path = tmp_path / "counts.py"
    path.write_text(
        "def _checked(raw: str) -> int:\n    if not raw:\n        raise ValueError('empty')\n    return int(raw)\n"
        "\n\n_checked('2')\n",
        encoding="utf-8",
    )
    [finding] = analyze([_RULE], [path])
    assert (finding.line, finding.severity) == (7, Severity.ERROR)


@pytest.mark.parametrize(
    ("source", "other", "expected"),
    [
        pytest.param(_FUNCTION, "from app.client import _refresh\n", [], id="imported"),
        pytest.param(_FUNCTION, "from app import client\n\nclient._refresh('b')\n", [], id="module-attribute"),
        pytest.param(_FUNCTION, "patch('app.client._refresh')\n", [], id="patched"),
        pytest.param(_FUNCTION, "def broken(:\n    _refresh\n", [], id="unreadable-file"),
        pytest.param(_FUNCTION, "def _refresh() -> int:\n    return 1\n", _WARNED, id="another-function"),
        pytest.param(_FUNCTION, "def _refresh_all() -> int:\n    return 1\n", _WARNED, id="longer-name"),
        pytest.param(_NESTED.replace("add_row", "_refresh"), "client._refresh(1)\n", _WARNED, id="nested-function"),
        pytest.param(_METHOD, "Client()._refresh('b')\n", [], id="method-called"),
        pytest.param(_METHOD, "class Quiet:\n    def _refresh(self, token): ...\n", [], id="mixin-method"),
        pytest.param(_METHOD, "class Quiet:\n    async def _refresh(self, token): ...\n", [], id="mixin-async-method"),
        pytest.param(_METHOD, "class Quiet(Client):\n    _refresh = quiet\n", [], id="overridden-by-a-value"),
        pytest.param(_METHOD, "class Quiet(Client):\n    pass\n", _WARNED, id="subclass-keeps-it"),
        pytest.param(_INHERITS, "class Base:\n    def _refresh(self, token): ...\n", [], id="declared-by-a-base"),
        pytest.param(
            _INHERITS, "class Base(Port):\n    pass\n\n\nclass Port(Protocol):\n    pass\n", _WARNED, id="known-bases"
        ),
        pytest.param(
            _INHERITS,
            "from textual import Widget\n\n\nclass Base(Widget):\n    pass\n",
            [],
            id="library-base-of-a-base",
        ),
        pytest.param(_INHERITS, "", [], id="missing-base"),
        pytest.param(
            _INHERITS, "class Base: ...\n\n\nif vendorlib.OK:\n    Base = vendorlib.Base\n", [], id="base-also-assigned"
        ),
        pytest.param(
            _INHERITS.replace(
                "from app.other import Base\n",
                "if TYPE_CHECKING:\n    from app.other import Base\nelse:\n    Base = make()\n",
            ),
            "class Base: ...\n",
            [],
            id="imported-base-also-assigned",
        ),
        pytest.param(
            "from textual import Widget\n" + _INHERITS, "class Base: ...\n", _WARNED, id="base-after-another-import"
        ),
        pytest.param(_INHERITS.replace("(Base)", "(other.Base)"), "class Base: ...\n", [], id="base-of-a-module"),
        pytest.param(_INHERITS, "from app.ports import Port as Base\n", _WARNED, id="re-exported-base"),
        pytest.param(_INHERITS, "class Base(Base):\n    pass\n", [], id="class-above-itself"),
    ],
)
def test_reads_the_other_files(tmp_path: Path, source: str, other: str, expected: list[tuple[str, Severity]]) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "app" / "ports.py").write_text("class Port: ...\n", encoding="utf-8")
    path = tmp_path / "app" / "client.py"
    path.write_text(source, encoding="utf-8")
    (tmp_path / "app" / "other.py").write_text(other, encoding="utf-8")
    assert _reported(path) == expected


@pytest.mark.parametrize(
    ("name", "text", "expected"),
    [
        ("pyproject.toml", "[project.scripts]\nclient = 'client:_refresh'\n", []),
        ("jobs.yaml", "run: client._refresh\n", []),
        ("notebook.ipynb", '{"source": ["import client\\n_refresh()"]}', []),
        ("client.pyi", "def _refresh(token: str) -> bool: ...\n", []),
        ("build/client_tasks.py", "from client import _refresh\n", []),
        ("notes.md", "The token is refreshed here.\n", _WARNED),
    ],
)
def test_reads_files_the_index_leaves_out(
    tmp_path: Path, name: str, text: str, expected: list[tuple[str, Severity]]
) -> None:
    path = tmp_path / "client.py"
    path.write_text(_FUNCTION, encoding="utf-8")
    (tmp_path / name).parent.mkdir(exist_ok=True)
    (tmp_path / name).write_text(text, encoding="utf-8")
    assert _reported(path) == expected


def test_reads_a_base_class_of_another_project_in_the_repository(tmp_path: Path) -> None:
    (tmp_path / ".git").rmdir()
    base = tmp_path / "shared" / "app" / "ports" / "base.py"
    base.parent.mkdir(parents=True)
    base.write_text("class Base: ...\n", encoding="utf-8")
    path = tmp_path / "api" / "app" / "client.py"
    path.parent.mkdir(parents=True)
    path.write_text(_INHERITS.replace("app.other", "app.ports.base"), encoding="utf-8")
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(["git", "-C", tmp_path, "add", "-A"], check=True)
    assert _reported(path) == _WARNED


def test_silent_outside_a_repository(tmp_path: Path) -> None:
    (tmp_path / ".git").rmdir()
    path = tmp_path / "client.py"
    path.write_text(_FUNCTION, encoding="utf-8")
    assert _reported(path) == []
