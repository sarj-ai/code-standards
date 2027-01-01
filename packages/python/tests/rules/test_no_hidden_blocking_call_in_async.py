from collections import Counter
import sys
from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_hidden_blocking_call_in_async import NoHiddenBlockingCallInAsync


if TYPE_CHECKING:
    from pathlib import Path
    from types import FrameType

    from sarj_python_lint.rule_base import Diagnostic


_IMPORTS: Final = (
    "import contextlib\nimport functools\nimport os\nimport shutil\nimport subprocess\nimport time\n"
    "import urllib.request\nfrom importlib import resources\nfrom pathlib import Path\n"
    "import anyio\nimport asyncio\nimport httpx\nimport requests\n"
)
_HELPER: Final = "def load():\n    return open('a')\n"
_MKDIR_HELPERS: Final = (
    "def create(root: Path):\n    root.mkdir()\n"
    "def jobs(root: Path, names):\n    return (create(root / name) for name in names)\n"
)
_MKDIR_THEN_LOAD: Final = (
    "from pathlib import Path\ndef prepare(root: Path):\n    root.mkdir()\n    return load()\n" + _HELPER
)
_PREPARE_CALLER: Final = "async def show(root):\n    return prepare(root)\n"
_CALLER: Final = "async def show():\n    return load()\n"
_STORE: Final = (
    "class Store:\n"
    "    def _load(self):\n"
    "        return open('a')\n"
    "    async def show(self):\n"
    "        return self._load()\n"
)


def _check(tmp_path: Path, source: str, *, name: str = "app/service.py") -> list[Diagnostic]:
    file = tmp_path / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(source)
    return analyze([NoHiddenBlockingCallInAsync.id], [file])


def _found(tmp_path: Path, source: str) -> list[tuple[int, str]]:
    return [
        (item.line - _IMPORTS.count("\n"), item.message.partition(" Await")[0].partition("; await")[0])
        for item in _check(tmp_path, _IMPORTS + source)
    ]


def test_documented_examples() -> None:
    verify_native_rule(NoHiddenBlockingCallInAsync, analyze)


def test_helper_finding(tmp_path: Path) -> None:
    [finding] = _check(tmp_path, _HELPER + _CALLER)

    assert (finding.line, finding.col, finding.severity) == (4, 12, Severity.WARNING)
    assert finding.message == (
        "`load` blocks the event loop: it calls `open`. Await `asyncio.to_thread(load, ...)` instead."
    )


@pytest.mark.parametrize(
    ("call", "primitive"),
    [
        ("time.sleep(1)", "time.sleep"),
        ("subprocess.run(['git'])", "subprocess.run"),
        ("subprocess.check_output(['git'])", "subprocess.check_output"),
        ("os.system('git')", "os.system"),
        ("requests.post('u')", "requests.post"),
        ("httpx.get('u')", "httpx.get"),
        ("urllib.request.urlopen('u')", "urllib.request.urlopen"),
        ("shutil.copytree('a', 'b')", "shutil.copytree"),
        ("Path('a').read_text()", "Path.read_text"),
        ("Path('a').resolve().read_bytes()", "Path.read_bytes"),
        ("Path('a').open()", "Path.open"),
        ("Path('a').mkdir()", "Path.mkdir"),
        ("Path('a').absolute().read_text()", "Path.read_text"),
        ("Path('a').expanduser().read_text()", "Path.read_text"),
        ("Path('a').with_suffix('.txt').read_text()", "Path.read_text"),
        ("Path.home().joinpath('a').read_text()", "Path.read_text"),
        ("[path.read_text() for path in Path('a').rglob('*')]", "Path.read_text"),
        ("shutil.copy('a', 'b')", "shutil.copy"),
        ("shutil.copy2('a', 'b')", "shutil.copy2"),
        ("shutil.copyfile('a', 'b')", "shutil.copyfile"),
        ("shutil.make_archive('a', 'zip')", "shutil.make_archive"),
        ("shutil.move('a', 'b')", "shutil.move"),
        ("[open(name) for name in ('a', 'b')]", "open"),
    ],
)
def test_blocking_helper_body(tmp_path: Path, call: str, primitive: str) -> None:
    source = f"def load():\n    return {call}\n" + _CALLER

    assert _found(tmp_path, source) == [(4, f"`load` blocks the event loop: it calls `{primitive}`.")]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("store.read_text()", id="untyped-receiver"),
        pytest.param("anyio.Path('a').read_text()", id="async-path"),
        pytest.param("Path('a').exists()", id="other-path-method"),
        pytest.param("subprocess.Popen(['git'])", id="does-not-wait"),
        pytest.param("requests.Session()", id="no-request"),
        pytest.param("lambda: open('a')", id="lambda"),
        pytest.param("(yield open('a'))", id="generator"),
    ],
)
def test_helper_that_does_not_block(tmp_path: Path, body: str) -> None:
    assert _found(tmp_path, f"def load(store):\n    return {body}\n" + _CALLER) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("@functools.cache\n" + _HELPER + _CALLER, id="cached"),
        pytest.param("from functools import cache\n@cache\n" + _HELPER + _CALLER, id="cached-by-name"),
        pytest.param("@contextlib.contextmanager\n" + _HELPER + _CALLER, id="context-manager"),
        pytest.param(
            _HELPER + "@functools.cache\ndef parse():\n    return load()\nasync def show():\n    parse()\n",
            id="cached-caller",
        ),
        pytest.param("async " + _HELPER + _CALLER, id="async-helper"),
        pytest.param(
            "def load():\n    def read():\n        return open('a')\n    return read\n" + _CALLER, id="nested"
        ),
        pytest.param("def open(name):\n    return name\n" + _HELPER + _CALLER, id="shadowed-open"),
        pytest.param(_HELPER + "load = make()\n" + _CALLER, id="rebound"),
        pytest.param(
            _HELPER + "def reset():\n    global load\n    load = make()\n" + _CALLER, id="rebound-through-global"
        ),
        pytest.param("from other import *\n" + _HELPER + _CALLER, id="star-import"),
        pytest.param(_HELPER + "async def show(load):\n    return load()\n", id="shadowed-by-parameter"),
        pytest.param(_HELPER + "async def show():\n    await asyncio.to_thread(load)\n", id="passed-by-reference"),
        pytest.param(_HELPER + "async def show():\n    return lambda: load()\n", id="called-in-lambda"),
        pytest.param(
            _HELPER + "async def show():\n    def read():\n        return load()\n    await asyncio.to_thread(read)\n",
            id="called-in-nested-function",
        ),
        pytest.param(_HELPER + "def show():\n    return load()\n", id="sync-caller"),
        pytest.param(_HELPER + "@contextlib.asynccontextmanager\n" + _CALLER, id="async-context-manager"),
        pytest.param(_HELPER + "@registry.lifespan\n" + _CALLER, id="lifespan"),
        pytest.param(_HELPER + "@app.on_event('startup')\n" + _CALLER, id="startup-hook"),
        pytest.param(
            "@app.on_event('startup')\nasync def show(root: Path):\n    root.parent.mkdir()\n", id="startup-mkdir"
        ),
        pytest.param(_HELPER + _CALLER + "asyncio.run(show())\n", id="asyncio-program"),
        pytest.param(_HELPER + _CALLER + "anyio.run(show)\n", id="anyio-program"),
        pytest.param(_HELPER + _CALLER + "with asyncio.Runner() as r:\n    r.run(show())\n", id="runner-program"),
        pytest.param(_HELPER + _CALLER + "import uvloop\nuvloop.run(show())\n", id="uvloop-program"),
        pytest.param(_HELPER + _CALLER + "import trio\ntrio.run(show)\n", id="trio-program"),
        pytest.param(_HELPER + _CALLER + "from asyncio import run as go\ngo(show())\n", id="renamed-program"),
        pytest.param(_HELPER + "@app.before_serving\n" + _CALLER, id="serving-hook"),
        pytest.param(_HELPER + _CALLER + "app = FastAPI(on_startup=[show])\n", id="listed-startup-hook"),
        pytest.param(_HELPER + _CALLER + "app = Starlette(on_startup=(show,))\n", id="startup-hook-in-a-tuple"),
        pytest.param(_HELPER + _CALLER + "app = Litestar(lifespan=show)\n", id="lifespan-argument"),
        *(
            pytest.param(
                _HELPER + _CALLER.replace("show", hook) + f"def build(app):\n    app.{hook}.append({hook})\n",
                id=f"hook-named-{hook}",
            )
            for hook in ("on_cleanup", "on_shutdown", "on_startup")
        ),
        pytest.param(_HELPER + _CALLER + "make_loop().run_until_complete(show())\n", id="own-loop-program"),
        pytest.param(
            "import asyncclick as click\n" + _HELPER + "@click.command()\n" + _CALLER, id="asyncclick-program"
        ),
        pytest.param(
            _HELPER + _CALLER + "def build(app):\n    app.on_startup.append(show)\n", id="appended-startup-hook"
        ),
        pytest.param(
            _HELPER + _CALLER + "def build(app):\n    app.add_event_handler('startup', show)\n", id="added-startup-hook"
        ),
        pytest.param(
            _HELPER + _CALLER + "@contextlib.asynccontextmanager\nasync def lifespan():\n    await show()\n    yield\n",
            id="startup-step",
        ),
        pytest.param(_HELPER + "async def show(tool):\n    return tool.load()\n", id="other-receiver"),
    ],
)
def test_helper_near_misses(tmp_path: Path, source: str) -> None:
    assert _found(tmp_path, source) == []


def test_startup_step_that_a_request_also_calls(tmp_path: Path) -> None:
    source = (
        _HELPER
        + _CALLER
        + "@contextlib.asynccontextmanager\nasync def lifespan():\n    await show()\n    yield\n"
        + "async def handle():\n    return await show()\n"
    )

    assert [line for line, _ in _found(tmp_path, source)] == [4]


def test_startup_hook_that_a_request_also_calls(tmp_path: Path) -> None:
    source = (
        _HELPER
        + _CALLER.replace("show", "on_startup")
        + "def build(app):\n    app.on_startup.append(on_startup)\nasync def request():\n    await on_startup()\n"
    )

    assert len(_found(tmp_path, source)) == 1


@pytest.mark.parametrize("start", ["asyncio.create_task(show())", "await tasks.start(show)"])
def test_background_task_that_a_lifespan_starts(tmp_path: Path, start: str) -> None:
    source = (
        _HELPER + _CALLER + "@contextlib.asynccontextmanager\nasync def lifespan():\n" + f"    {start}\n    yield\n"
    )

    assert [line for line, _ in _found(tmp_path, source)] == [4]


def test_function_added_to_an_ordinary_list(tmp_path: Path) -> None:
    source = _HELPER + _CALLER + "def build(handlers):\n    handlers.append(show)\n"

    assert [line for line, _ in _found(tmp_path, source)] == [4]


def test_async_functions_that_call_each_other(tmp_path: Path) -> None:
    source = _HELPER + "async def show():\n    load()\n    await again()\nasync def again():\n    await show()\n"

    assert [line for line, _ in _found(tmp_path, source)] == [4]


def test_long_and_repeated_startup_chains(tmp_path: Path) -> None:
    steps = "".join(f"async def step{i}():\n    await step{i + 1}()\n    await step{i + 1}()\n" for i in range(1500))
    source = f"{_HELPER}@app.on_event('startup')\nasync def start():\n    await step0()\n{steps}async def step1500():\n    load()\n"

    assert _found(tmp_path, source) == []


def test_path_rebound_many_times(tmp_path: Path) -> None:
    source = _direct("path = root / name\n" + "        path = path / name\n" * 60 + "        path.read_text()")

    assert len(_found(tmp_path, source)) == 1


def test_listed_function_that_is_not_a_startup_hook(tmp_path: Path) -> None:
    assert len(_found(tmp_path, _HELPER + _CALLER + "app = FastAPI(handlers=[show])\n")) == 1


def test_looks_for_owners_only_when_a_call_blocks(tmp_path: Path) -> None:
    called: Counter[str] = Counter()

    def record(frame: FrameType, event: str, _: object) -> None:
        called[frame.f_code.co_qualname] += event == "call"

    sys.setprofile(record)
    try:
        _check(tmp_path, "async def show(x):\n    print(x)\n    str(x)\n    len(x)\n")
    finally:
        sys.setprofile(None)

    assert (called["_Module._primitive"] > 0, called["_Module.owner"]) == (True, 0)


def test_recursive_helper_without_an_async_caller(tmp_path: Path) -> None:
    assert _found(tmp_path, "def load(depth):\n    open('a')\n    load(depth)\nasync def show(): ...\n") == []


def test_import_time_calls_do_not_block_the_loop(tmp_path: Path) -> None:
    assert _found(tmp_path, "def load(text=open('a')):\n    return text\nTEXT = load()\n" + _CALLER) == []


def test_reports_each_blocking_function_once_at_its_shortest_chain(tmp_path: Path) -> None:
    source = (
        _HELPER
        + "def parse():\n    return load()\n"
        + "def recurse():\n    recurse()\n    return parse()\n"
        + "async def show():\n    recurse()\n    parse()\n    load()\n    load()\n"
    )

    assert _found(tmp_path, source) == [(11, "`load` blocks the event loop: it calls `open`.")]


def test_names_the_chain_to_the_blocking_call(tmp_path: Path) -> None:
    source = (
        "def load():\n    open('a')\n    time.sleep(1)\n"
        "def parse():\n    return load()\n"
        "def render():\n    return parse()\n"
        "async def show():\n    render()\n    render()\n"
    )

    assert _found(tmp_path, source) == [
        (9, "`render` blocks the event loop: it calls `parse`, which calls `load`, which calls `open`.")
    ]


def test_one_finding_for_a_call_that_blocks_twice(tmp_path: Path) -> None:
    source = (
        _HELPER + "def rest():\n    time.sleep(1)\ndef both():\n    load()\n    rest()\nasync def show():\n    both()\n"
    )

    assert _found(tmp_path, source) == [(9, "`both` blocks the event loop: it calls `load`, which calls `open`.")]


def test_mkdir_does_not_displace_an_existing_helper_finding(tmp_path: Path) -> None:
    [finding] = _check(tmp_path, _MKDIR_THEN_LOAD + _PREPARE_CALLER)

    assert finding.message.startswith("`prepare` blocks the event loop: it calls `load`, which calls `open`")


def test_mkdir_does_not_displace_an_existing_finding_inside_an_imported_helper(tmp_path: Path) -> None:
    _check(tmp_path, _MKDIR_THEN_LOAD, name="shop/files.py")
    (tmp_path / "pyproject.toml").touch()

    [finding] = _check(tmp_path, "from shop.files import prepare\n" + _PREPARE_CALLER, name="shop/service.py")

    assert finding.message.startswith("`prepare` blocks the event loop: it calls `load`, which calls `open`")


@pytest.mark.parametrize("create", ["root.mkdir()", "make(root)"])
def test_mkdir_does_not_displace_a_finding_from_an_imported_helper(tmp_path: Path, create: str) -> None:
    _check(
        tmp_path,
        "from pathlib import Path\ndef make(root: Path):\n    root.mkdir()\n" + _HELPER,
        name="shop/files.py",
    )
    (tmp_path / "pyproject.toml").touch()
    source = (
        "from pathlib import Path\nfrom shop.files import load, make\n"
        f"def prepare(root: Path):\n    {create}\n    return load()\n"
        "async def show(root):\n    return prepare(root)\n"
    )

    [finding] = _check(tmp_path, source, name="shop/service.py")

    assert finding.message.startswith("`prepare` blocks the event loop: it calls `load`, which calls `open`")


@pytest.mark.parametrize(
    ("source", "line"),
    [
        pytest.param(_STORE, 5, id="method"),
        pytest.param(_STORE.replace("    def _load(self)", "    @staticmethod\n    def _load()"), 6, id="static"),
        pytest.param(
            _STORE.replace("    def _load(self)", "    @classmethod\n    def _load(cls)").replace("self._", "cls._"),
            6,
            id="class",
        ),
        pytest.param(_STORE + "class Other:\n    def _load(self): ...\n", 5, id="unrelated-class"),
        pytest.param(
            "from typing import override\n" + _STORE.replace("    def _load", "    @override\n    def _load"),
            7,
            id="override",
        ),
        pytest.param(
            "from typing_extensions import override\n"
            + _STORE.replace("    def _load", "    @override\n    def _load"),
            7,
            id="backported-override",
        ),
        pytest.param(_STORE + "class Store(Store): ...\n", 5, id="extended-under-its-own-name"),
        pytest.param(_STORE + "class Child(Store):\n    def other(self): ...\n", 5, id="child-keeps-it"),
    ],
)
def test_blocking_method(tmp_path: Path, source: str, line: int) -> None:
    [(found, _)] = _found(tmp_path, source)

    assert found == line


@pytest.mark.parametrize(
    "source",
    [
        pytest.param("import abc\n" + _STORE.replace("    def", "    @abc.abstractmethod\n    def", 1), id="abstract"),
        pytest.param(_STORE.replace("    def", "    @functools.cached_property\n    def", 1), id="cached-property"),
        pytest.param(_STORE + "class Child(Store):\n    def _load(self): ...\n", id="overridden"),
        pytest.param(
            _STORE + "class Child(Store): ...\nclass Grandchild(Child):\n    def _load(self): ...\n",
            id="overridden-below",
        ),
        pytest.param(_STORE + "def install(store):\n    store._load = make()\n", id="assigned"),
        pytest.param(_STORE.replace("self._load()", "self.other._load()"), id="other-object"),
        pytest.param(_STORE.replace("self._load()", "store._load()"), id="other-variable"),
        pytest.param(
            "class Reader:\n    def _load(self):\n        return open('a')\n"
            + _STORE.replace("        return open('a')\n", "        return 1\n"),
            id="same-name-in-another-class",
        ),
    ],
)
def test_method_near_misses(tmp_path: Path, source: str) -> None:
    assert _found(tmp_path, source) == []


@pytest.mark.parametrize(
    ("imported", "called"),
    [
        ("from shop.files import load", "load"),
        ("from .files import load", "load"),
        ("from shop.files import load as fetch", "fetch"),
        ("from shop import files", "files.load"),
        ("import shop.files as files", "files.load"),
    ],
)
@pytest.mark.parametrize(("body", "primitive"), [("open('a')", "open"), ("Path('a').mkdir()", "Path.mkdir")])
def test_helper_of_another_module(tmp_path: Path, imported: str, called: str, body: str, primitive: str) -> None:
    _check(tmp_path, f"from pathlib import Path\ndef load():\n    return {body}\n", name="shop/files.py")
    (tmp_path / "pyproject.toml").touch()

    [finding] = _check(tmp_path, f"{imported}\nasync def show():\n    return {called}()\n", name="shop/service.py")

    assert finding.message.startswith(f"`{called}` blocks the event loop: it calls `{primitive}` in `files.py`.")


@pytest.mark.parametrize(
    ("imported", "called", "count"),
    [
        ("from calendar import load", "load", 0),
        ("import calendar", "calendar.load", 0),
        ("from .calendar import load", "load", 1),
        ("from .calendar import load\nfrom .other import *", "load", 0),
    ],
)
def test_import_that_may_name_another_module(tmp_path: Path, imported: str, called: str, count: int) -> None:
    _check(tmp_path, _HELPER, name="shop/calendar.py")
    (tmp_path / "pyproject.toml").touch()
    source = f"{imported}\nasync def show():\n    return {called}()\n"

    assert len(_check(tmp_path, source, name="shop/service.py")) == count


def test_functions_of_another_module_that_share_a_blocking_function(tmp_path: Path) -> None:
    _check(
        tmp_path,
        _HELPER + "def prices():\n    prices()\n    return load()\ndef names():\n    return prices()\n",
        name="shop/files.py",
    )
    (tmp_path / "pyproject.toml").touch()

    [finding] = _check(
        tmp_path,
        "from shop.files import names, prices\nasync def show():\n    return names(), prices()\n",
        name="shop/service.py",
    )

    assert finding.message.startswith(
        "`names` blocks the event loop: it calls `prices`, which calls `load`, which calls `open` in `files.py`."
    )


@pytest.mark.parametrize(
    "helper",
    [
        pytest.param("@functools.cache\n" + _HELPER, id="cached"),
        pytest.param("def load():\n    return 1\n", id="harmless"),
        pytest.param(_HELPER + "load = make()\n", id="rebound"),
        pytest.param(
            _HELPER.replace("load", "read") + "@functools.cache\ndef load():\n    return read()\n", id="cached-caller"
        ),
        pytest.param("class load:\n    def __init__(self):\n        open('a')\n", id="class"),
    ],
)
def test_near_misses_of_another_module(tmp_path: Path, helper: str) -> None:
    _check(tmp_path, _IMPORTS + helper, name="shop/files.py")
    (tmp_path / "pyproject.toml").touch()

    source = "import json\nfrom shop.files import load\nasync def show():\n    json.loads('1')\n    return load()\n"
    assert _check(tmp_path, source, name="shop/service.py") == []


@pytest.mark.parametrize(
    ("setup", "primitive"),
    [
        pytest.param("(root / name).read_text()", "Path.read_text", id="joined"),
        pytest.param("(self._root / name).read_text()", "Path.read_text", id="annotated-field"),
        pytest.param("self.home.write_text('')", "Path.write_text", id="class-field"),
        pytest.param("self.cache.read_bytes()", "Path.read_bytes", id="assigned-field"),
        pytest.param("Path(__file__).with_name('a').read_bytes()", "Path.read_bytes", id="with-name"),
        pytest.param("root.parent.read_text()", "Path.read_text", id="parent"),
        pytest.param("path = root / name; path.mkdir()", "Path.mkdir", id="mkdir-derived-local"),
        pytest.param("self._root.parent.mkdir()", "Path.mkdir", id="mkdir-parent-field"),
        pytest.param("(root / label_for(root.resolve)).mkdir()", "Path.mkdir", id="mkdir-with-method-reference"),
        pytest.param("[(root / part).mkdir() for part in name]", "Path.mkdir", id="mkdir-eager-comprehension"),
        pytest.param("(part for part in ((root / 'cache').mkdir() or name))", "Path.mkdir", id="mkdir-first-iterable"),
        pytest.param("Path(__file__).parents[1].read_bytes()", "Path.read_bytes", id="parents"),
        pytest.param("Path.cwd().read_text()", "Path.read_text", id="cwd"),
        pytest.param("resources.files('app').joinpath('a').read_text()", "Path.read_text", id="resource"),
        pytest.param("path = root / name; path.write_text('')", "Path.write_text", id="derived-local"),
        pytest.param("path = root.with_name(name); path.read_text()", "Path.read_text", id="renamed-local"),
        pytest.param(
            "path = Path(name); path = path / name; path.read_text()", "Path.read_text", id="rebound-to-a-path"
        ),
        pytest.param(
            "[path.read_text() for path in sorted((root / name).glob('*'))]", "Path.read_text", id="sorted-glob"
        ),
        pytest.param(
            "[path.read_text() for path in sorted(root / n for n in name)]", "Path.read_text", id="generated-paths"
        ),
        pytest.param("for path in root.iterdir():\n            path.read_text()", "Path.read_text", id="loop"),
        pytest.param("path: 'Path' = root / name; path.read_text()", "Path.read_text", id="quoted-local"),
        pytest.param("(path := root / name).exists(); path.read_text()", "Path.read_text", id="assignment-expression"),
        pytest.param(
            "all_paths = [root / n for n in name]; all_paths[0].read_text()", "Path.read_text", id="built-list"
        ),
        pytest.param("locate(name).read_text()", "Path.read_text", id="annotated-return"),
        pytest.param("quoted.read_text()", "Path.read_text", id="quoted-annotation"),
        pytest.param("(maybe or root).read_text()", "Path.read_text", id="fallback"),
        pytest.param("(root / name).open()", "Path.open", id="open"),
        pytest.param("root.open()", "Path.open", id="open-annotated-parameter"),
        pytest.param("path: Path = root / name; path.open()", "Path.open", id="open-annotated-local"),
        pytest.param("(path := root / name).open()", "Path.open", id="open-assignment-expression"),
        pytest.param("(path := Path(name)).read_text()", "Path.read_text", id="read-assignment-expression"),
        pytest.param("self._root.resolve().read_text()", "Path.read_text", id="resolved-field"),
        pytest.param(
            "path = root.resolve()\n        path.read_text()", "Path.read_text", id="resolved-on-another-line"
        ),
        pytest.param("shutil.rmtree(name)", "shutil.rmtree", id="rmtree"),
    ],
)
def test_direct_call_that_ruff_misses(tmp_path: Path, setup: str, primitive: str) -> None:
    [finding] = _check(tmp_path, _IMPORTS + _direct(setup))

    assert finding.message == (f"`{primitive}` blocks the event loop here; await it through `asyncio.to_thread`.")


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param("root.read_text()", id="annotated-parameter"),
        pytest.param("root.mkdir()", id="mkdir-annotated-parameter"),
        pytest.param("Path(name).mkdir()", id="mkdir-constructor"),
        pytest.param("root.resolve().mkdir()", id="mkdir-after-ruff-owned-resolve"),
        pytest.param("(root.resolve() / name).mkdir()", id="mkdir-derived-after-ruff-owned-resolve"),
        pytest.param("Path(name).read_text()", id="constructor"),
        pytest.param("path = Path(name); path.read_text()", id="constructed-local"),
        pytest.param("path: Path = root / name; path.read_text()", id="annotated-local"),
        pytest.param("(path := Path(name)).exists(); path.read_text()", id="constructed-in-expression"),
        pytest.param("path = Path(name)\n        path.read_text()\n        path = root / name", id="rebound-later"),
        pytest.param("root.resolve().read_text()", id="resolved"),
        pytest.param("root.absolute().read_text()", id="absolute"),
        pytest.param("root.expanduser().read_text()", id="expanded"),
        pytest.param("(root.resolve() / name).open()", id="resolved-parent"),
        pytest.param("Path(name).open()", id="constructor-open"),
        pytest.param("path = Path(name); path.open()", id="constructed-local-open"),
        pytest.param("[path.read_text() for path in root.glob('*')]", id="glob-on-the-same-line"),
        pytest.param("time.sleep(1)", id="sleep"),
        pytest.param("open(name)", id="builtin-open"),
    ],
)
def test_direct_call_that_ruff_reports(tmp_path: Path, setup: str) -> None:
    assert _found(tmp_path, _direct(setup)) == []


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param("(name / 'a').read_text()", id="untyped"),
        pytest.param("(self.other / 'a').read_text()", id="unknown-field"),
        pytest.param("(self.mixed / 'a').read_text()", id="field-with-another-value"),
        pytest.param("path = root / name; path = name; path.read_text()", id="rebound-to-something-else"),
        pytest.param("path, _ = root / name; path.read_text()", id="unpacked"),
        pytest.param("(name or root).read_text()", id="either"),
        pytest.param("root.stat().read_text()", id="not-a-path-method"),
        pytest.param("(anyio.Path('a') / name).read_text()", id="async-path"),
        pytest.param("(anyio.Path('a') / name).mkdir()", id="mkdir-async-path"),
        pytest.param("resources.files('app').joinpath('cache').mkdir()", id="mkdir-resource-traversable"),
        pytest.param("self.mixed.mkdir()", id="mkdir-mixed-field"),
        pytest.param("await self._root.parent.mkdir()", id="mkdir-awaited"),
        pytest.param("await asyncio.to_thread(self._root.parent.mkdir)", id="mkdir-in-thread"),
        pytest.param("anywhere(name).read_text()", id="unannotated-return"),
        pytest.param("unknown.read_text()", id="undefined"),
        pytest.param("[path.read_text() for path in paths]", id="element-of-a-collection"),
        pytest.param("remote[root].read_text()", id="mapping-with-path-keys"),
        pytest.param("(either / name).read_text()", id="quoted-union"),
        pytest.param("find(root).open()", id="callable-that-takes-a-path"),
        pytest.param("await (root / name).read_text()", id="awaited"),
        pytest.param("httpx.stream('GET', name)", id="stream"),
    ],
)
def test_direct_call_on_an_unproven_path(tmp_path: Path, setup: str) -> None:
    assert _found(tmp_path, _direct(setup)) == []


def test_mkdir_on_a_path_with_an_aliased_annotation(tmp_path: Path) -> None:
    source = (
        "from pathlib import Path as LocalPath\n"
        "class Store:\n"
        "    output: LocalPath\n"
        "    async def create(self):\n"
        "        self.output.parent.mkdir(parents=True, exist_ok=True)\n"
    )

    [finding] = _check(tmp_path, source)

    assert (finding.line, finding.col, finding.severity) == (5, 9, Severity.WARNING)
    assert finding.message.startswith("`Path.mkdir` blocks the event loop here")


@pytest.mark.parametrize(
    ("sorter", "expected"),
    [
        pytest.param("", 1, id="builtin"),
        pytest.param("def sorted(items):\n    return remote_paths()\n", 0, id="shadowed"),
    ],
)
def test_mkdir_after_sorting_paths(tmp_path: Path, sorter: str, expected: int) -> None:
    source = sorter + (
        "async def prepare(root: Path, names):\n"
        "    for folder in sorted(root / name for name in names):\n"
        "        folder.mkdir()\n"
    )

    assert len(_found(tmp_path, source)) == expected


_DEFERRED_JOBS: Final = pytest.mark.parametrize(
    "expression",
    [
        pytest.param("((root / name).mkdir() for name in names)", id="direct"),
        pytest.param("(create(root / name) for name in names)", id="call"),
        pytest.param("jobs(root, names)", id="wrapper"),
    ],
)


def _in_thread(helpers: str, expression: str) -> str:
    return (
        f"import asyncio\nfrom pathlib import Path\n{helpers}"
        f"async def prepare(root: Path, names):\n    await asyncio.to_thread(list, {expression})\n"
    )


@_DEFERRED_JOBS
def test_mkdir_deferred_to_a_thread(tmp_path: Path, expression: str) -> None:
    assert _check(tmp_path, _in_thread(_MKDIR_HELPERS, expression)) == []


@_DEFERRED_JOBS
def test_imported_mkdir_deferred_to_a_thread(tmp_path: Path, expression: str) -> None:
    _check(tmp_path, "from pathlib import Path\n" + _MKDIR_HELPERS, name="shop/paths.py")
    (tmp_path / "pyproject.toml").touch()
    source = _in_thread("from shop.paths import create, jobs\n", expression)

    assert _check(tmp_path, source, name="shop/service.py") == []


def _direct(body: str) -> str:
    return (
        "def locate(name) -> Path:\n    return name\n"
        "def anywhere(name) -> Path:\n    return name\n"
        "def anywhere(name):\n    return name\n"
        "class Store:\n"
        "    home: Path\n"
        "    def __init__(self, root: Path, name):\n"
        "        self._root: Path = root\n"
        "        self.cache = root / 'cache'\n"
        "        self.mixed = root\n"
        "        self.mixed = name\n"
        "    async def show(self, name, root: Path, paths: list[Path], quoted: 'Path', maybe: Path | None,\n"
        "                   remote: dict[Path, Blob], either: 'Path | Blob', find: Callable[[Path], Blob]):\n"
        f"        {body}\n"
        "class Other:\n"
        "    def __init__(self, name):\n"
        "        self.cache = name\n"
    )


@pytest.mark.parametrize("name", ["tests/service.py", "app/testing/service.py", "app/generated/service.py"])
def test_excluded_files(tmp_path: Path, name: str) -> None:
    assert _check(tmp_path, _HELPER + _CALLER, name=name) == []
