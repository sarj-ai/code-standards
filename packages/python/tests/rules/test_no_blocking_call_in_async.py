from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_blocking_call_in_async import NoBlockingCallInAsync


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS: Final = """\
import asyncio
import subprocess
import time
import urllib.request
from contextlib import asynccontextmanager
from functools import cache, lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Final

import httpx
import requests

"""
_STORE: Final = (
    _IMPORTS
    + """\
class Base:
    def inherited(self, name):
        return open(name)


class Store(Base):
    folder: Path

    def __init__(self, root: Path) -> None:
        self._root = root
        self._text = None
        self._texts = {}

    @property
    def home(self) -> Path:
        return self._root

    def _file(self, name) -> Path:
        return self._root / name

    def _read(self, name):
        return (self._root / name).read_text()

    async def _awaited(self, name):
        return name

"""
)


def _analyze(root: Path, source: str, *, filename: str = "app/store.py") -> list[Diagnostic]:
    target = root / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(source, encoding="utf-8")
    return analyze([NoBlockingCallInAsync.id], [target])


def _helper(body: str, *, decorator: str = "") -> str:
    return f"{_IMPORTS}async def load(path: Path):\n    return helper(path)\n\n{decorator}def helper(path: Path):\n    {body}\n"


def _method(body: str) -> str:
    return f"{_STORE}    async def load(self, name, given):\n        {body}\n"


def test_documented_examples() -> None:
    assert verify_native_rule(NoBlockingCallInAsync, analyze) == 4


@pytest.mark.parametrize(
    "body",
    [
        "return open(path)",
        "return path.read_text()",
        "return path.read_bytes()",
        "path.write_text('a')",
        "path.write_bytes(b'a')",
        "with path.open() as stream: return stream.read()",
        "return subprocess.run(['ls'])",
        "return subprocess.check_output(['ls'])",
        "return subprocess.check_call(['ls'])",
        "return subprocess.Popen(['ls'])",
        "time.sleep(1)",
        "return urllib.request.urlopen('https://example.com')",
        "return httpx.get('https://example.com')",
        "return requests.post('https://example.com')",
        "import shutil; shutil.copytree(path, path / 'a')",
        "import torch; return torch.load(path)",
        "return httpx.Client().get('https://example.com')",
        "with httpx.Client() as client: return client.get('https://example.com')",
        "return [part.read_text() for part in sorted(path.rglob('*.md'))]",
        "for part in path.iterdir(): part.read_text()",
        "path = path / 'a'; return path.read_text()",
        "return Path(__file__).parents[1].joinpath('a').read_text()",
        "return files('app').joinpath('a').read_text()",
        "return (path if path else Path('a')).parent.read_text()",
        "import subprocess as sp; return sp.run(['ls'])",
    ],
)
def test_reports_a_helper_that_blocks(tmp_path: Path, body: str) -> None:
    [finding] = _analyze(tmp_path, _helper(body))

    assert (finding.code, finding.severity, finding.line, finding.col) == ("SARJ825", Severity.WARNING, 15, 12)


@pytest.mark.parametrize(
    "body",
    [
        "return path.name",
        "return path.exists()",
        "return path.config.read_text()",
        "return lambda: path.read_text()",
        "yield path.read_text()",
        "return asyncio.to_thread(path.read_text)",
        "open = str; return open(path)",
        "return httpx.AsyncClient()",
        "client = httpx.AsyncClient(); return client.get('https://example.com')",
    ],
)
def test_accepts_a_helper_that_does_not_block(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, _helper(body)) == []


@pytest.mark.parametrize("decorator", ["@cache\n", "@lru_cache(maxsize=4)\n", "@asynccontextmanager\n", "@in_thread\n"])
def test_accepts_a_cached_or_wrapped_helper(tmp_path: Path, decorator: str) -> None:
    assert _analyze(tmp_path, _helper("return path.read_text()", decorator=decorator)) == []


@pytest.mark.parametrize(
    "body",
    [
        "return given or self._read(name)",
        "return Store._read(self, name)",
        "return self.inherited(name)",
        "return [self._read(item) for item in name]",
        "return self._file(name).read_text()",
        "return self.home.read_text()",
        "return self.folder.read_text()",
        "return self._root.read_text()",
        "return (self._root / name).read_bytes()",
        "with (self._root / name).open() as stream: return stream.read()",
        "path = self._root / name; path.write_text(given)",
        "if (path := self._root / name): return path.read_text()",
        "return (given or self._root).read_text()",
    ],
)
def test_reports_methods_and_joined_paths(tmp_path: Path, body: str) -> None:
    [finding] = _analyze(tmp_path, _method(body))

    assert finding.line == 41


@pytest.mark.parametrize(
    "body",
    [
        "return await asyncio.to_thread(self._read, name)",
        "return await asyncio.to_thread(lambda: self._read(name))",
        "return await asyncio.get_running_loop().run_in_executor(None, self._read, name)",
        "return await self._awaited(name)",
        "return await self._file(name).read_text()",
        "async with self._file(name).open() as stream: return stream",
        "return given.read_text()",
        "return given._read(name)",
        "return self._unknown.read_text()",
        "return self._file(name)",
    ],
)
def test_accepts_calls_off_the_event_loop(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, _method(body)) == []


@pytest.mark.parametrize(
    "body",
    [
        "path.read_text()",
        "Path('a').read_text()",
        "Path('a').open()",
        "name = Path('a'); name.read_text()",
        "name: Path = path / 'a'; name.read_text()",
        "(name := Path('a')); name.read_text()",
        "open(path)",
        "time.sleep(1)",
        "subprocess.run(['ls'])",
        "requests.get('https://example.com')",
        "path.resolve().read_text()",
        "Path('a').expanduser().read_text()",
        "path = Path(path); path.open()",
        "name: Path = Path('a'); name.open()",
    ],
)
def test_leaves_what_ruff_reports_to_ruff(tmp_path: Path, body: str) -> None:
    assert _analyze(tmp_path, f"{_IMPORTS}async def load(path: Path | None):\n    {body}\n") == []


@pytest.mark.parametrize(
    "body",
    [
        "path.open()",
        "ROOT.read_text()",
        "FINAL.read_text()",
        "copy = path; copy.read_text()",
        "path = Path(path); path.read_text()",
        "copy: Path = path / 'a'; copy.open()",
        "('a' / path).read_text()",
        "path.joinpath('a').read_text()",
    ],
)
def test_reports_paths_that_ruff_does_not_follow(tmp_path: Path, body: str) -> None:
    source = (
        f"{_IMPORTS}ROOT = Path(__file__).parent\nFINAL: Final = Path('a')\n\nasync def load(path: Path):\n    {body}\n"
    )

    assert len(_analyze(tmp_path, source)) == 1


def test_follows_three_calls_and_no_more(tmp_path: Path) -> None:
    helpers = "".join(f"def step{n}(path: Path):\n    return step{n + 1}(path)\n\n" for n in (1, 2, 3))
    source = f"{_IMPORTS}async def load(path: Path):\n    return {{}}(path)\n\n{helpers}def step4(path: Path):\n    return path.read_text()\n"

    assert len(_analyze(tmp_path, source.format("step2"))) == 1
    assert _analyze(tmp_path, source.format("step1")) == []


def test_reports_each_helper_once_per_function(tmp_path: Path) -> None:
    source = _helper("return path.read_text()").replace("return helper(path)", "return helper(path), helper(path)")
    [finding] = _analyze(tmp_path, source)

    assert finding.message == (
        "`helper(...)` blocks the event loop in async `load`: it reaches `read_text` on line 18. "
        "Move the blocking part into `await asyncio.to_thread(...)`; keep changes to shared state on the event loop."
    )


def test_names_the_joined_path(tmp_path: Path) -> None:
    [finding] = _analyze(tmp_path, _method("(self._root / name).write_text(given)"))

    assert finding.message == (
        "`write_text` blocks the event loop in async `load`. "
        "Write `await asyncio.to_thread((self._root / name).write_text, ...)`."
    )


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("if self._text is None:\n            self._text = self._read(name)", 0),
        ("if name not in self._texts:\n            self._texts[name] = self._read(name)", 0),
        ("if self._text is None:\n            self._other = self._read(name)", 1),
        ("self._texts[name] = self._read(name)", 1),
        ("self._text = self._text or self._read(name)", 0),
        ("self._text = self._read(name) if self._text is None else self._text", 0),
        ("self._text = given or self._read(name)", 1),
        ("if name == self._text:\n            return\n        text = self._read(name)\n        self._text = name", 1),
        ("if name == self._text:\n            return\n        text = self._read(name)\n        self._text = text", 0),
        ("print(self._text)\n        self._text = self._read(name)", 1),
        ("self._text = self._read(name)\n        if self._text:\n            return", 1),
        (
            "kept = self._texts.get(name)\n        if kept:\n            return\n        self._texts[name] = self._read(name)",
            0,
        ),
        (
            "if self._text is None:\n            with self._file(name).open() as file:\n                self._text = file.read()",
            0,
        ),
        ("if self._text is None:\n            self._file(name).write_text(given)\n        self._text = given", 1),
    ],
)
def test_accepts_a_read_that_fills_a_field_once(tmp_path: Path, body: str, count: int) -> None:
    assert len(_analyze(tmp_path, _method(body))) == count


@pytest.mark.parametrize(
    ("body", "count"),
    [
        ("if path not in SEEN:\n        SEEN[path] = path.read_text()", 0),
        ("global TEXT\n    if TEXT is None:\n        TEXT = path.read_text()", 0),
        ("seen = {}\n    if path not in seen:\n        seen[path] = path.read_text()", 1),
    ],
)
def test_accepts_a_module_cache(tmp_path: Path, body: str, count: int) -> None:
    assert len(_analyze(tmp_path, _helper(body) + "\nSEEN = {}\nTEXT = None\n")) == count


@pytest.mark.parametrize(
    ("filename", "suffix"),
    [
        ("app/__main__.py", ""),
        ("scripts/load.py", ""),
        ("tests/test_load.py", ""),
        ("app/store.py", "\nif __name__ == '__main__':\n    print()\n"),
        ("app/store.py", "\ndef start():\n    asyncio.run(load(Path('a')))\n"),
    ],
)
def test_accepts_scripts_and_tests(tmp_path: Path, filename: str, suffix: str) -> None:
    assert _analyze(tmp_path, _helper("return path.read_text()") + suffix, filename=filename) == []


@pytest.mark.parametrize(
    ("name", "suffix", "count"),
    [
        ("app_lifespan", "", 0),
        ("on_startup", "", 0),
        ("resources", "\napp = FastAPI(lifespan=resources)\n", 0),
        ("resources", "", 1),
        ("warm", "\napp = Starlette(on_startup=[warm])\n", 0),
        ("warm", "\napp = Starlette(on_error=[warm])\n", 1),
        ("_prepare", "\nasync def lifespan(app):\n    await _prepare(app)\n    yield\n", 0),
        ("prepare", "\nasync def lifespan(app):\n    await prepare(app)\n    yield\n", 1),
        ("_prepare", "\nasync def lifespan(app):\n    asyncio.create_task(_prepare(app))\n    yield\n", 1),
        (
            "_prepare",
            "\nasync def lifespan(app):\n    await _prepare(app)\n\nasync def serve(app):\n    await _prepare(app)\n",
            1,
        ),
    ],
)
def test_accepts_startup_code(tmp_path: Path, name: str, suffix: str, count: int) -> None:
    source = _helper("return path.read_text()").replace("async def load", f"async def {name}")

    assert len(_analyze(tmp_path, source + suffix)) == count


def test_a_method_does_not_hide_the_builtin(tmp_path: Path) -> None:
    source = f"{_IMPORTS}class Store:\n    def open(self):\n        return 1\n\n    def _read(self):\n        return open('a')\n\n    async def load(self):\n        return self._read()\n"

    assert len(_analyze(tmp_path, source)) == 1


@pytest.mark.parametrize(
    ("event", "count"),
    [("startup", 0), ("message", 1)],
)
def test_accepts_a_registered_startup_hook(tmp_path: Path, event: str, count: int) -> None:
    source = _helper("return path.read_text()").replace("async def", f"@app.on_event('{event}')\nasync def")

    assert len(_analyze(tmp_path, source)) == count


@pytest.mark.parametrize(
    "app",
    ["from fastapi import FastAPI\napp = FastAPI()", "from starlette.applications import Starlette\napp = Starlette()"],
    ids=["fastapi", "starlette"],
)
@pytest.mark.parametrize(
    "start", ["if __name__ == '__main__':\n    serve(app)\n", "asyncio.run(serve(app))\n"], ids=["guard", "run"]
)
def test_a_served_app_is_no_script(tmp_path: Path, app: str, start: str) -> None:
    source = f"{_helper('return path.read_text()')}\n{app}\n\n{start}"

    assert len(_analyze(tmp_path, source)) == 1
    assert _analyze(tmp_path, source, filename="scripts/serve.py") == []


def test_an_async_path_joined_to_a_path_is_no_path(tmp_path: Path) -> None:
    source = f"{_IMPORTS}async def load(remote, path: Path):\n    return asyncio.gather((remote / path).read_text())\n"

    assert _analyze(tmp_path, source) == []


@pytest.mark.parametrize(
    ("guard", "count"),
    [
        ("self._text is None", 0),
        ("not self._text", 0),
        ("self._text.is_old()", 1),
        ("self._texts", 1),
        ("given", 1),
    ],
)
@pytest.mark.parametrize("fill", ["self._text = self._read('a')", "text = self._read('a'); self._text = text"])
def test_accepts_a_helper_that_fills_the_checked_field(tmp_path: Path, guard: str, count: int, fill: str) -> None:
    source = _method(f"if {guard}:\n            self._fill()") + f"\n    def _fill(self):\n        {fill}\n"

    assert len(_analyze(tmp_path, source)) == count


def test_reports_a_helper_that_stores_something_else_in_the_checked_field(tmp_path: Path) -> None:
    source = _method("if name != self._text:\n            self._fill(name)")
    source += "\n    def _fill(self, name):\n        self._texts = self._read(name)\n        self._text = name\n"

    assert len(_analyze(tmp_path, source)) == 1


@pytest.mark.parametrize(
    "signature",
    [
        "@route(responses=helper())\nasync def load():",
        "async def load(given=helper()):",
        "async def load(given: helper()):",
        "async def load() -> helper():",
        "@route((ROOT / 'a').read_text())\nasync def load(given=(ROOT / 'a').read_text()):",
        "async def load():\n    return shown()\n\ndef shown(given=helper()):",
    ],
    ids=["decorator", "default", "annotation", "return", "path", "helper-default"],
)
def test_accepts_a_call_that_runs_at_import(tmp_path: Path, signature: str) -> None:
    source = f"{_IMPORTS}ROOT = Path('a').parent\n\ndef helper():\n    return (ROOT / 'a').read_text()\n\n{signature}\n    return 1\n"

    assert _analyze(tmp_path, source) == []


def test_follows_many_dependent_variables_quickly(tmp_path: Path) -> None:
    steps = "".join(
        f"        v{n} = given(v{n - 3}, v{n - 2}, v{n - 1}, v{n - 3}, v{n - 2}, v{n - 1})\n" for n in range(3, 43)
    )
    source = _method("if self._text:\n            return\n        v0 = v1 = v2 = self._read(name)")

    assert len(_analyze(tmp_path, f"{source}{steps}        self._texts = v42\n")) == 1
    assert _analyze(tmp_path, f"{source}{steps}        self._text = v42\n") == []


def test_honours_a_suppression(tmp_path: Path) -> None:
    source = _helper("return path.read_text()").replace(
        "return helper(path)", "return helper(path)  # sarj-noqa: SARJ825 -- runs once"
    )

    assert _analyze(tmp_path, source) == []
