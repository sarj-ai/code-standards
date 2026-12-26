from typing import TYPE_CHECKING, Final

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_asyncio_mark_in_auto_mode import NoAsyncioMarkInAutoMode


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_AUTO: Final = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
_TEST: Final = "async def test_reply():\n    assert await reply()\n"
_MARKED: Final = f"import pytest\n\n\n@pytest.mark.asyncio\n{_TEST}"


def _analyze(
    root: Path,
    source: str = _MARKED,
    *,
    config: str = _AUTO,
    config_name: str = "pyproject.toml",
    conftest: str = "",
    filename: str = "test_reply.py",
    extra_files: dict[str, str] | None = None,
) -> list[Diagnostic]:
    tests = root / "tests"
    tests.mkdir(exist_ok=True)
    (root / config_name).write_text(config, encoding="utf-8")
    (tests / "conftest.py").write_text(conftest, encoding="utf-8")
    for rel_path, content in (extra_files or {}).items():
        path = root / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    target = tests / filename
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([NoAsyncioMarkInAutoMode.id], [target])


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_MARKED, f"import pytest\n\n\n{_TEST}", id="bare"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio()\n"), f"import pytest\n\n\n{_TEST}", id="empty-call"),
        pytest.param(
            _MARKED.replace("asyncio\n", "asyncio(loop_scope=None)\n"),
            f"import pytest\n\n\n{_TEST}",
            id="explicit-none-loop-scope",
        ),
        pytest.param(_MARKED.replace("\n", "\r\n"), f"import pytest\n\n\n{_TEST}".replace("\n", "\r\n"), id="crlf"),
        pytest.param(
            f"import pytest\n\n\n@pytest.mark.slow\n@pytest.mark.asyncio\n@pytest.mark.db\n{_TEST}",
            f"import pytest\n\n\n@pytest.mark.slow\n@pytest.mark.db\n{_TEST}",
            id="between-other-marks",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.slow)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(x):\n    assert x == 1\n",
            "import pytest\n\n\n@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.slow)])\n"
            "async def test_reply(x):\n    assert x == 1\n",
            id="parametrize-with-plain-non-async-param-mark",
        ),
        pytest.param(
            "import pytest\n\n\nasync def _stream_attempt():\n    pass\n\n\nasync def _file_attempt():\n    pass\n\n\n"
            "@pytest.mark.parametrize('attempt', [_stream_attempt, _file_attempt])\n"
            "@pytest.mark.asyncio\nasync def test_reply(attempt):\n    await attempt()\n",
            "import pytest\n\n\nasync def _stream_attempt():\n    pass\n\n\nasync def _file_attempt():\n    pass\n\n\n"
            "@pytest.mark.parametrize('attempt', [_stream_attempt, _file_attempt])\n"
            "async def test_reply(attempt):\n    await attempt()\n",
            id="parametrize-with-local-plain-functions",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.parametrize('x', [(-1, 'a'), (1 + 2, str(3))])\n"
            "@pytest.mark.asyncio\nasync def test_reply(x):\n    assert x\n",
            "import pytest\n\n\n@pytest.mark.parametrize('x', [(-1, 'a'), (1 + 2, str(3))])\n"
            "async def test_reply(x):\n    assert x\n",
            id="parametrize-with-tuples-and-scalar-builtins",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.parametrize('x', range(2))\n"
            "@pytest.mark.asyncio\nasync def test_reply(x):\n    assert x >= 0\n",
            "import pytest\n\n\n@pytest.mark.parametrize('x', range(2))\nasync def test_reply(x):\n    assert x >= 0\n",
            id="parametrize-with-builtin-range",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestReply:\n    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            "import pytest\n\n\nclass TestReply:\n    async def test_reply(self):\n        pass\n",
            id="method",
        ),
        pytest.param(
            f"import pytest\n\npytestmark = [pytest.mark.db, pytest.mark.asyncio]\n\n\n@pytest.mark.asyncio\n{_TEST}",
            f"import pytest\n\npytestmark = [pytest.mark.db, pytest.mark.asyncio]\n\n\n{_TEST}",
            id="other-module-marks",
        ),
        pytest.param(
            f"import pytest\n\n\ndef _describe(pytest: str) -> str:\n    return pytest.upper()\n\n\n"
            f"@pytest.mark.asyncio\n{_TEST}",
            f"import pytest\n\n\ndef _describe(pytest: str) -> str:\n    return pytest.upper()\n\n\n{_TEST}",
            id="shadowed-pytest-param-in-helper",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestScoped:\n    pytestmark = pytest.mark.asyncio(loop_scope='class')\n\n"
            "    async def test_shared(self):\n        pass\n\n\n@pytest.mark.asyncio\nasync def test_unrelated():\n"
            "    pass\n",
            "import pytest\n\n\nclass TestScoped:\n    pytestmark = pytest.mark.asyncio(loop_scope='class')\n\n"
            "    async def test_shared(self):\n        pass\n\n\nasync def test_unrelated():\n    pass\n",
            id="class-scoped-pytestmark-does-not-hide-sibling-test",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestPlain:\n    pytestmark = pytest.mark.db\n\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            "import pytest\n\n\nclass TestPlain:\n    pytestmark = pytest.mark.db\n\n"
            "    async def test_reply(self):\n        pass\n",
            id="class-plain-pytestmark",
        ),
    ],
)
def test_deletes_the_redundant_mark(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ805", Severity.ERROR)
    assert apply_fixes(before, finding.fixes) == after
    assert _analyze(tmp_path, after) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_MARKED.replace("asyncio\n", "asyncio  # slow loop\n"), id="same-line"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio(loop_scope=None)  # note\n"), id="none-scope-comment"),
        pytest.param(_MARKED.replace("@", "# Needs its own loop.\n@"), id="line-above"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio\n# Covers a lost reply.\n"), id="line-below"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio(\n)\n"), id="several-lines"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio(\n    loop_scope=None,\n)\n"), id="multiline-none-scope"),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.severity == Severity.ERROR
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_MARKED.replace("asyncio\n", 'asyncio(loop_scope="session")\n'), id="loop-scope"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio(loop_factories=['uvloop'])\n"), id="loop-factories"),
        pytest.param(_MARKED.replace("asyncio", "anyio"), id="anyio"),
        pytest.param(_MARKED.replace("async def", "def").replace("await ", ""), id="sync-test"),
        pytest.param(_MARKED.replace("test_reply", "helper"), id="not-a-test"),
        pytest.param(
            _MARKED.replace("\n\n\n", '\n\npytestmark = pytest.mark.asyncio(loop_scope="module")\n\n\n'),
            id="overrides-module-mark",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.asyncio(loop_scope='class')\nclass TestReply:\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="overrides-class-mark",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestScoped:\n    pytestmark = pytest.mark.asyncio(loop_scope='class')\n\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="overrides-class-pytestmark",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import Base\n\n\nclass TestReply(Base):\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="class-may-inherit-a-mark",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import ClassLoopMeta\n\n\nclass TestReply(metaclass=ClassLoopMeta):\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="class-has-metaclass-keyword",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestSharedContract:\n    __test__ = False\n\n"
            "    @pytest.mark.asyncio\n    async def test_contract(self):\n        pass\n",
            id="class-opts-out-of-collection",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestSharedContract:\n    @pytest.mark.asyncio\n"
            "    async def test_contract(self):\n        pass\n\n\nTestSharedContract.__test__ = False\n",
            id="class-post-definition-opts-out",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestBase:\n    @pytest.mark.asyncio\n"
            "    async def test_isolated(self):\n        pass\n\n\n"
            "class TestScoped(TestBase):\n    pytestmark = pytest.mark.asyncio(loop_scope='class')\n\n"
            "    async def test_shared(self):\n        pass\n",
            id="class-subclassed-with-scoped-mark",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestBase:\n    @pytest.mark.asyncio\n"
            "    async def test_isolated(self):\n        pass\n\n\n"
            "TestScoped = type('TestScoped', (TestBase,), {'pytestmark': pytest.mark.asyncio(loop_scope='class')})\n",
            id="class-dynamically-subclassed",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestWithInit:\n    def __init__(self):\n        pass\n\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="class-defines-init",
        ),
        pytest.param(
            f"__test__ = False\n{_MARKED}",
            id="module-opts-out-of-collection",
        ),
        pytest.param(
            f"{_MARKED}\ntest_reply.__test__ = False\n",
            id="function-opts-out-of-collection",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import Base\n\n\nclass TestOuter(Base):\n    class TestReply:\n"
            "        @pytest.mark.asyncio\n        async def test_reply(self):\n            pass\n",
            id="outer-class-may-inherit-a-mark",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import SESSION\n\n\n@SESSION\nclass TestReply:\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="imported-class-mark",
        ),
        pytest.param(
            _MARKED.replace("import pytest\n", "import pytest\n\nfrom app.testing import SESSION\n").replace(
                "@pytest", "@SESSION\n@pytest"
            ),
            id="imported-decorator",
        ),
        pytest.param(
            _MARKED.replace("import pytest\n", "import pytest\n\nfrom app.testing import session_async\n").replace(
                "@pytest", "@session_async()\n@pytest"
            ),
            id="imported-decorator-call",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import SESSION\n\n\n"
            "@pytest.mark.parametrize('value', [pytest.param(1, marks=SESSION)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-param-unknown-mark",
        ),
        pytest.param(
            "import pytest\n\nfrom app.testing import SESSION, make_case\n\n\n"
            "@pytest.mark.parametrize('value', [make_case(1, marks=SESSION)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-helper-unknown-marks-keyword",
        ),
        pytest.param(
            "import pytest\n\nfrom .cases_helper import session_case\n\n\n"
            "@pytest.mark.parametrize('value', [session_case(1)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-imported-param-factory-call",
        ),
        pytest.param(
            "import pytest\n\nfrom .cases_helper import SESSION_CASES\n\n\n"
            "@pytest.mark.parametrize('value', SESSION_CASES)\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-imported-argvalues-name",
        ),
        pytest.param(
            "import pytest\n\nfrom .cases_helper import session_case\n\n\n"
            "@pytest.mark.parametrize('value', argvalues=[session_case(1)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-keyword-argvalues-factory-call",
        ),
        pytest.param(
            "import pytest\n\nfrom .cases_helper import session_case\n\n\n"
            "@pytest.mark.parametrize('value', [session_case(1) + 0])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-non-constant-binop",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.slow\nasync def _decorated():\n    pass\n\n\n"
            "@pytest.mark.parametrize('fn', [_decorated])\n"
            "@pytest.mark.asyncio\nasync def test_reply(fn):\n    await fn()\n",
            id="parametrize-decorated-local-callable",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.parametrize('value', [pytest.param(1, **EXTRA)])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-param-kwargs-unpack",
        ),
        pytest.param(
            f"import pytest\n\n\n@pytest.mark.anyio\n@pytest.mark.asyncio\n{_TEST}",
            id="stacked-anyio-mark",
        ),
        *(
            pytest.param(_MARKED.replace("\n\n\n", f"\n{line}\n\n\n"), id=line)
            for line in (
                "from app.testing import SESSION; pytestmark = SESSION",
                "from app.testing import SESSION; pytestmark = [pytest.mark.db, SESSION]",
                "from app.testing import pytestmark",
                "from .helpers import pytestmark",
                "from app.testing import *",
                "CASES = [pytest.param(1, marks=pytest.mark.asyncio(loop_scope='session'))]",
                "from app.testing import SESSION; CASES = [pytest.param(1, marks=SESSION)]",
                "SESSION = pytest.mark.asyncio(loop_scope='session')",
                "pytestmark = []; pytestmark += marks()",
            )
        ),
        pytest.param(
            f"{_MARKED}\n\ndef pytest_generate_tests(metafunc):\n    metafunc.definition.get_closest_marker('asyncio')\n",
            id="module-reads-the-mark",
        ),
        pytest.param(
            f"{_MARKED}\n\ndef pytest_generate_tests(metafunc):\n"
            "    closest = metafunc.definition.get_closest_marker\n"
            "    metafunc.parametrize('enabled', [closest('asyncio') is not None])\n",
            id="module-binds-mark-reader",
        ),
        pytest.param(
            f"from .hook_helpers import configure_suite\n{_MARKED}\n\n"
            "def pytest_generate_tests(metafunc):\n    configure_suite(metafunc)\n",
            id="module-hook-delegates-to-helper",
        ),
        pytest.param(
            f"from .loop_hooks import pytest_generate_tests as pytest_generate_tests\n{_MARKED}",
            id="module-reexports-pytest-hook",
        ),
        pytest.param(
            f"{_MARKED}\n\ndef helper(obj):\n    return 'pytestmark' in obj.__dict__\n",
            id="module-inspects-pytestmark-dict",
        ),
        pytest.param(
            f"pytest_plugins = load_plugins()\n{_MARKED}",
            id="module-dynamic-pytest-plugins",
        ),
    ],
)
def test_keeps_a_mark_that_says_something(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_skips_uncollected_test_module_filename(tmp_path: Path) -> None:
    assert _analyze(tmp_path, _MARKED, filename="shared_contracts.py") == []


@pytest.mark.parametrize(
    ("name", "config"),
    [
        ("pytest.toml", '[pytest]\nasyncio_mode = "auto"\n'),
        ("pyproject.toml", '[tool.pytest]\nasyncio_mode = "auto"\n'),
        (".pytest.ini", "[pytest]\nasyncio_mode = auto\n"),
        ("tox.ini", "[pytest]\nasyncio_mode = auto\n"),
        ("setup.cfg", "[tool:pytest]\nasyncio_mode = auto\n"),
    ],
)
def test_reads_every_pytest_configuration(tmp_path: Path, name: str, config: str) -> None:
    assert len(_analyze(tmp_path, config=config, config_name=name)) == 1


@pytest.mark.parametrize(
    ("name", "config"),
    [
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-ra"\n'),
        ("pyproject.toml", '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["--asyncio-mode=strict"]\n'),
        ("pyproject.toml", "[tool.pytest.ini_options\n"),
        ("pytest.ini", ""),
        ("tox.ini", "[pytest]\nasyncio_mode = strict\n"),
    ],
    ids=["no-mode", "overridden", "malformed", "empty-pytest-ini", "strict"],
)
def test_the_nearest_configuration_decides(tmp_path: Path, name: str, config: str) -> None:
    (tmp_path / "pyproject.toml").write_text(_AUTO, encoding="utf-8")
    package = tmp_path / "package"
    package.mkdir()
    assert _analyze(package, config=config, config_name=name) == []


def test_a_file_without_a_pytest_section_is_passed_over(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(_AUTO, encoding="utf-8")
    package = tmp_path / "package"
    package.mkdir()
    assert len(_analyze(package, config='[project]\nname = "app"\n')) == 1


def test_no_configuration(tmp_path: Path) -> None:
    assert _analyze(tmp_path, config="", config_name="README.md") == []


@pytest.mark.parametrize(
    ("conftest", "findings"),
    [
        pytest.param("item.get_closest_marker('asyncio')", 0, id="closest"),
        pytest.param("item.get_closest_marker(name='asyncio')", 0, id="closest-kw"),
        pytest.param("closest = item.get_closest_marker", 0, id="bound-reader"),
        pytest.param("list(item.iter_markers())", 0, id="every-mark"),
        pytest.param("item.get_closest_marker(name)", 0, id="unknown-name"),
        pytest.param("'asyncio' in item.keywords", 0, id="keywords"),
        pytest.param("item.add_marker(pytest.mark.asyncio(loop_scope='session'))", 0, id="added-last"),
        pytest.param("item.add_marker(marker=pytest.mark.asyncio(loop_scope='module'))", 0, id="added-keyword"),
        pytest.param("item.add_marker(pytest.mark.asyncio(loop_scope='session'), append=False)", 0, id="added-first"),
        pytest.param("item.add_marker(SESSION)", 0, id="added-unknown"),
        pytest.param("add = item.add_marker", 0, id="bound-add-marker"),
        pytest.param("if 'pytestmark' in obj.__dict__: pass", 0, id="pytestmark-dict"),
        pytest.param("getattr(obj, 'pytestmark', None)", 0, id="pytestmark-getattr"),
        pytest.param("obj.pytestmark", 0, id="pytestmark-attr"),
        pytest.param("pytest.mark.asyncio(loop_scope='module')(obj)", 0, id="direct-mark-call"),
        pytest.param(
            "from .loop_hooks import pytest_pycollect_makemodule as pytest_pycollect_makemodule\n",
            0,
            id="reexported-hook-import",
        ),
        pytest.param("from .loop_hooks import *\n", 0, id="wildcard-import-in-conftest"),
        pytest.param("pytest_pycollect_makemodule = make_hook()\n", 0, id="assigned-hook-in-conftest"),
        pytest.param(
            "def pytest_configure(config):\n    config.pluginmanager.register(Plugin())\n",
            0,
            id="pluginmanager-register",
        ),
        pytest.param(
            "from .hook_helpers import configure_suite\n\n"
            "def pytest_generate_tests(metafunc):\n    configure_suite(metafunc)\n",
            0,
            id="hook-delegates-to-helper",
        ),
        pytest.param(
            "def pytest_sessionstart(session):\n    session.config.option.asyncio_mode = 'strict'\n",
            0,
            id="sessionstart-mutates-asyncio-mode",
        ),
        pytest.param(
            "from .mode_helper import force_strict\n\ndef pytest_sessionstart(session):\n    force_strict(session)\n",
            0,
            id="sessionstart-delegates-to-helper",
        ),
        pytest.param("config._inicache['asyncio_mode'] = 'strict'\n", 0, id="inicache-override"),
        pytest.param(
            "def pytest_pycollect_makeitem(name, obj):\n    return None\n",
            0,
            id="makeitem-hook",
        ),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n    return [i for i in items if 'asyncio' in i.name]\n",
            0,
            id="modifyitems-references-asyncio",
        ),
        pytest.param("(", 0, id="malformed"),
        pytest.param("import pytest_asyncio\n", 1, id="imports-pytest-asyncio-package"),
        pytest.param("item.get_closest_marker('slow')", 1, id="other-mark"),
        pytest.param("item.get_closest_marker(name='slow')", 1, id="other-mark-kw"),
        pytest.param("item.add_marker(pytest.mark.slow)", 1, id="added-other"),
        pytest.param("item.add_marker(marker=pytest.mark.slow)", 1, id="added-other-kw"),
        pytest.param(
            "def pytest_collection_modifyitems(items):\n"
            "    items.sort(key=lambda item: item.get_closest_marker('start_first') is None)\n"
            "    for item in items:\n        item.add_marker(pytest.mark.slow)\n",
            1,
            id="modifyitems-only-other-marks",
        ),
        pytest.param(
            "from .collect_helper import apply_suite_mode\n\n"
            "def pytest_collect_file(file_path, parent):\n    apply_suite_mode(parent)\n",
            0,
            id="collect-file-hook-delegates-to-helper",
        ),
        pytest.param(
            "from .hook_wrap import enforce_strict\n\n@enforce_strict\ndef pytest_sessionstart(session):\n    pass\n",
            0,
            id="decorated-hook-with-unknown-wrapper",
        ),
        pytest.param(
            "import pytest\n\n@pytest.hookimpl(specname='pytest_pycollect_makemodule')\ndef custom_hook():\n    pass\n",
            0,
            id="hookimpl-unconditional-specname",
        ),
        pytest.param(
            "from .order_helper import mark_order\n\n"
            "def pytest_collection_modifyitems(items):\n    items.sort(key=mark_order)\n",
            0,
            id="modifyitems-sort-imported-key",
        ),
        pytest.param(
            "from .order_helper import mark_order\n\n"
            "def pytest_collection_modifyitems(items):\n    items.sort(key=lambda item: mark_order(item))\n",
            0,
            id="modifyitems-sort-lambda-calling-imported-key",
        ),
        pytest.param(
            "def _key(item):\n    return item.get_closest_marker('start_first') is None\n\n"
            "def pytest_collection_modifyitems(items):\n    items.sort(key=_key)\n",
            1,
            id="modifyitems-sort-safe-local-key",
        ),
        pytest.param(
            "def _key(item):\n    return item.get_closest_marker('asyncio') is None\n\n"
            "def pytest_collection_modifyitems(items):\n    items.sort(key=_key)\n",
            0,
            id="modifyitems-sort-unsafe-local-key",
        ),
        pytest.param(
            "from .fixtures import require_explicit_asyncio_mark as require_explicit_asyncio_mark\n",
            0,
            id="reexported-unresolved-fixture",
        ),
        pytest.param(
            "import pytest\nfrom .fixtures import check_request\n\n"
            "@pytest.fixture(autouse=True)\ndef _guard(request):\n    check_request(request)\n",
            0,
            id="fixture-passes-request-to-imported-helper",
        ),
        pytest.param(
            "import pytest\nfrom external_pkg.db import get_url, make_pool\n\n"
            "@pytest.fixture\ndef db_url():\n    return get_url()\n\n"
            "@pytest.fixture\nasync def pool():\n    async with make_pool() as conn:\n        yield conn\n",
            1,
            id="fixture-calls-imported-non-request-helpers",
        ),
        pytest.param(
            "import pytest\n\nTIMEOUT = pytest.mark.timeout(120)\n\n"
            "def pytest_collection_modifyitems(items):\n    for item in items:\n        item.add_marker(TIMEOUT)\n",
            0,
            id="module-global-mark-variable-stays-conservative",
        ),
        pytest.param(
            "from collections import Counter\nfrom contextlib import contextmanager\nimport gc\nimport logging\n"
            "import socket\nfrom typing import TYPE_CHECKING\nimport pytest\n\n"
            "if TYPE_CHECKING:\n    from collections.abc import Generator\n\n"
            "def _check_counts(items):\n"
            "    counts = Counter(item.nodeid.partition('[')[0] for item in items if sum(1 for _ in item.iter_markers('parametrize')) > 1)\n"
            "    if any(v > 10 for v in counts.values()):\n        raise pytest.UsageError('too many')\n\n"
            "@contextmanager\ndef _preserve_logs():\n"
            "    logger = logging.getLogger('driver')\n    level = logger.level\n"
            "    try:\n        yield\n    finally:\n        logger.setLevel(level)\n\n"
            "@pytest.hookimpl(trylast=True)\ndef pytest_configure(config):\n"
            "    sock = getattr(getattr(config, 'db', None), 'sock', None)\n"
            "    if isinstance(sock, socket.socket):\n        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)\n"
            "    config.addinivalue_line('filterwarnings', 'ignore:demo')\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    _check_counts(items)\n"
            "    items.sort(key=lambda item: item.get_closest_marker('start_first') is None)\n\n"
            "@pytest.hookimpl(wrapper=True)\ndef pytest_runtest_protocol():\n"
            "    with _preserve_logs():\n        return (yield)\n\n"
            "@pytest.hookimpl(wrapper=True)\ndef pytest_collection():\n"
            "    gc.disable()\n    try:\n        return (yield)\n    finally:\n        gc.enable()\n        gc.collect()\n        gc.freeze()\n",
            1,
            id="root-conftest-same-file-helpers-not-blinded",
        ),
        pytest.param(
            "import pytest\n\n"
            "class _LocalShardPlugin:\n"
            "    def __init__(self, config):\n        self._root = config.rootpath\n"
            "    def pytest_ignore_collect(self, collection_path):\n        return collection_path.resolve() == self._root or None\n\n"
            "def pytest_configure(config):\n"
            "    other = config.pluginmanager.get_plugin('splitplugin')\n"
            "    if other:\n        config.pluginmanager.unregister(other)\n"
            "    config.pluginmanager.register(_LocalShardPlugin(config), 'local-shard')\n",
            1,
            id="same-file-plugin-class-registered-safely",
        ),
        pytest.param(
            "import pytest\n\n"
            "class _UnsafeLocalPlugin:\n"
            "    def pytest_pycollect_makemodule(self):\n        return None\n\n"
            "def pytest_configure(config):\n"
            "    config.pluginmanager.register(_UnsafeLocalPlugin(), 'unsafe')\n",
            0,
            id="same-file-plugin-class-with-unsafe-hook",
        ),
        pytest.param("{'asyncio': asyncio.SelectorEventLoop}", 1, id="loop-factory-name"),
    ],
)
def test_a_conftest_that_reads_marks_keeps_them(tmp_path: Path, conftest: str, findings: int) -> None:
    assert len(_analyze(tmp_path, conftest=conftest)) == findings


@pytest.mark.parametrize(
    ("conftest", "extra_files", "findings"),
    [
        pytest.param(
            "pytest_plugins = ['tests.plugin_hooks']\n",
            {
                "tests/plugin_hooks.py": (
                    "import pytest\n"
                    "def pytest_pycollect_makemodule():\n"
                    "    outcome = yield\n"
                    "    outcome.get_result().add_marker(pytest.mark.asyncio(loop_scope='module'))\n"
                )
            },
            0,
            id="local-plugin-adds-async-mark",
        ),
        pytest.param(
            "pytest_plugins = ['tests.plugin_a']\n",
            {
                "tests/plugin_a.py": "pytest_plugins = ('tests.plugin_b',)\n",
                "tests/plugin_b.py": "import pytest\ndef check(item):\n    return item.get_closest_marker('asyncio')\n",
            },
            0,
            id="transitive-local-plugin-reads-mark",
        ),
        pytest.param(
            "pytest_plugins = ['tests.clean_plugin']\n",
            {
                "tests/clean_plugin.py": (
                    "import pytest\n"
                    "def pytest_addoption(parser):\n"
                    "    parser.addoption('--live', action='store_true', default=False)\n"
                    "def pytest_collection_modifyitems(config, items):\n"
                    "    skip_live = pytest.mark.skip(reason='need --live')\n"
                    "    for item in items:\n"
                    "        if 'live' in item.keywords and not config.getoption('--live'):\n"
                    "            item.add_marker(skip_live)\n"
                    "        for marker in (pytest.mark.slow, pytest.mark.db):\n"
                    "            item.add_marker(marker)\n"
                )
            },
            1,
            id="clean-local-plugin-with-safe-hooks-still-reports",
        ),
        pytest.param(
            "from .fixtures import require_explicit_asyncio_mark as require_explicit_asyncio_mark\n",
            {
                "tests/fixtures.py": (
                    "import pytest\n\n"
                    "@pytest.fixture(autouse=True)\n"
                    "def require_explicit_asyncio_mark(request):\n"
                    "    marks = getattr(request.function, 'pytestmark', ())\n"
                    "    assert any(mark.name == 'asyncio' for mark in marks)\n"
                )
            },
            0,
            id="reexported-local-fixture-reads-pytestmark",
        ),
        pytest.param(
            "from .fixtures import sample_value as sample_value\n",
            {"tests/fixtures.py": ("import pytest\n\n@pytest.fixture\ndef sample_value():\n    return 1\n")},
            1,
            id="reexported-clean-local-fixture-still-reports",
        ),
        pytest.param(
            "pytest_plugins = get_plugins()\n",
            {},
            0,
            id="dynamic-pytest-plugins-abstains",
        ),
        pytest.param(
            "pytest_plugins = ['unknown_external_plugin']\n",
            {},
            0,
            id="unresolvable-plugin-abstains",
        ),
    ],
)
def test_pytest_plugins_in_conftest(tmp_path: Path, conftest: str, extra_files: dict[str, str], findings: int) -> None:
    assert len(_analyze(tmp_path, conftest=conftest, extra_files=extra_files)) == findings


@pytest.mark.parametrize(
    ("config", "extra_files", "findings"),
    [
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "suite_plugin"]\npythonpath = ["."]\n',
            {
                "suite_plugin.py": (
                    "def pytest_sessionstart(session):\n    session.config.option.asyncio_mode = 'strict'\n"
                )
            },
            0,
            id="addopts-list-loads-unsafe-plugin",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-ra -psuite_plugin"\npythonpath = ["."]\n',
            {
                "suite_plugin.py": (
                    "def pytest_sessionstart(session):\n    session.config.option.asyncio_mode = 'strict'\n"
                )
            },
            0,
            id="addopts-string-short-p-loads-unsafe-plugin",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "unknown_plugin"]\n',
            {},
            0,
            id="addopts-unresolvable-plugin-abstains",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "no:cacheprovider"]\n',
            {},
            1,
            id="addopts-disable-non-asyncio-plugin-still-reports",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "no:asyncio"]\n',
            {},
            0,
            id="addopts-disable-asyncio-plugin-abstains",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "clean_plugin"]\npythonpath = ["."]\n',
            {"clean_plugin.py": "import pytest\n@pytest.fixture\ndef sample():\n    return 1\n"},
            1,
            id="addopts-clean-local-plugin-still-reports",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "marker_plugin"]\npythonpath = ["."]\n',
            {
                "marker_plugin.py": (
                    "def pytest_configure(config):\n"
                    "    config.addinivalue_line('markers', 'db: needs a test database')\n"
                )
            },
            1,
            id="addopts-plugin-registers-non-asyncio-marker-still-reports",
        ),
        pytest.param(
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-p", "marker_plugin"]\npythonpath = ["."]\n',
            {
                "marker_plugin.py": (
                    "def pytest_configure(config):\n"
                    "    config.addinivalue_line('markers', 'asyncio: custom asyncio mark')\n"
                )
            },
            0,
            id="addopts-plugin-registers-asyncio-marker-abstains",
        ),
    ],
)
def test_addopts_plugins(tmp_path: Path, config: str, extra_files: dict[str, str], findings: int) -> None:
    assert len(_analyze(tmp_path, config=config, extra_files=extra_files)) == findings


@pytest.mark.parametrize(
    ("conftest", "source", "extra_files", "findings"),
    [
        pytest.param(
            "from helpers import async_guard\n\ndef pytest_sessionstart(session):\n    async_guard.configure(session)\n",
            _MARKED,
            {
                "helpers/__init__.py": "",
                "helpers/async_guard.py": "def configure(session):\n    session.config.option.asyncio_mode = 'strict'\n",
            },
            0,
            id="from-pkg-import-submodule-resolves-submodule",
        ),
        pytest.param(
            "import policy\n\ndef pytest_collection_modifyitems(items):\n    policy.update(items)\n",
            _MARKED,
            {
                "policy.py": (
                    "def update(items):\n    for item in items:\n        assert getattr(item.obj, 'pytestmark', ())\n"
                )
            },
            0,
            id="imported-module-method-matching-container-method-name",
        ),
        pytest.param(
            "import helpers.guard\nimport helpers.noop\n\n"
            "def pytest_sessionstart(session):\n"
            "    if helpers.noop.ENABLED:\n"
            "        helpers.guard.apply_mode(session)\n",
            _MARKED,
            {
                "helpers/__init__.py": "",
                "helpers/noop.py": "ENABLED = True\n",
                "helpers/guard.py": "def apply_mode(session):\n    session.config.option.asyncio_mode = 'strict'\n",
            },
            0,
            id="dotted-imports-preserve-distinct-submodules",
        ),
        pytest.param(
            "",
            "import pytest\nfrom guard_helper import verify\n\n"
            "@pytest.fixture(autouse=True)\ndef require_mark(request):\n    verify(request)\n\n"
            "@pytest.mark.asyncio\nasync def test_reply():\n    assert True\n",
            {
                "guard_helper.py": (
                    "def verify(request):\n    assert any(m.name == 'asyncio' for m in getattr(request.function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-file-fixture-forwards-request-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom guard_helper import verify\n\n"
            "@pytest.mark.asyncio\nasync def test_reply(request):\n    verify(request)\n",
            {
                "guard_helper.py": (
                    "def verify(request):\n    assert any(m.name == 'asyncio' for m in getattr(request.function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-function-forwards-request-to-helper",
        ),
        pytest.param(
            "import pytest\nfrom guard_helper import verify\n\n"
            "@pytest.fixture\ndef current_req(request):\n    return request\n\n"
            "@pytest.fixture(autouse=True)\ndef enforce_mark(current_req):\n    verify(current_req)\n",
            _MARKED,
            {
                "guard_helper.py": (
                    "def verify(req):\n    assert any(m.name == 'asyncio' for m in getattr(req.function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="transitive-request-carrying-fixture",
        ),
        pytest.param(
            "import os\nfrom mode_helper import apply_mode\n\n"
            "match os.getenv('MODE', 'strict'):\n"
            "    case 'strict':\n"
            "        def pytest_sessionstart(session):\n"
            "            apply_mode(session)\n",
            _MARKED,
            {"mode_helper.py": "def apply_mode(session):\n    session.config.option.asyncio_mode = 'strict'\n"},
            0,
            id="hook-defined-inside-match-block",
        ),
        pytest.param(
            "from checker import check_items\n\n"
            "class GuardPlugin:\n"
            "    def __init__(self, fn):\n        self._fn = fn\n        self._items = []\n"
            "    def pytest_collection_modifyitems(self, items):\n        self._items.extend(items)\n"
            "    def pytest_collection_finish(self):\n        self._fn(self._items)\n\n"
            "def pytest_configure(config):\n    config.pluginmanager.register(GuardPlugin(check_items))\n",
            _MARKED,
            {
                "checker.py": (
                    "def check_items(items):\n    for item in items:\n        assert getattr(item.obj, 'pytestmark', ())\n"
                )
            },
            0,
            id="local-plugin-class-stores-tainted-items-and-calls-callback",
        ),
        pytest.param(
            "import os\nfrom mode_helper import apply_mode\n\n"
            "class SuitePlugin:\n"
            "    if os.getenv('ALLOW_AUTO') != '1':\n"
            "        def pytest_sessionstart(self, session):\n"
            "            apply_mode(session)\n\n"
            "def pytest_configure(config):\n    config.pluginmanager.register(SuitePlugin())\n",
            _MARKED,
            {"mode_helper.py": "def apply_mode(session):\n    session.config.option.asyncio_mode = 'strict'\n"},
            0,
            id="local-plugin-class-hook-inside-if-block",
        ),
        pytest.param(
            "from guard_key import score\n\ndef pytest_collection_modifyitems(items):\n    if items:\n        max(items, key=score)\n",
            _MARKED,
            {"guard_key.py": "def score(item):\n    return len(getattr(item.obj, 'pytestmark', ()))\n"},
            0,
            id="max-key-callback-on-tainted-items",
        ),
        pytest.param(
            "import functools\nfrom guard_key import combine\n\n"
            "def pytest_collection_modifyitems(items):\n    if items:\n        functools.reduce(combine, items)\n",
            _MARKED,
            {"guard_key.py": "def combine(a, b):\n    return a if getattr(a.obj, 'pytestmark', ()) else b\n"},
            0,
            id="stdlib-higher-order-function-with-imported-callback",
        ),
        pytest.param(
            "",
            "import pytest\n\n\nclass TestBase:\n    @pytest.mark.asyncio\n    async def test_isolated(self):\n        assert True\n",
            {
                "tests/test_scoped.py": (
                    "import pytest\nfrom test_reply import TestBase\n\n"
                    "class TestScoped(TestBase):\n"
                    "    pytestmark = pytest.mark.asyncio(loop_scope='class')\n"
                )
            },
            0,
            id="cross-file-subclass-overrides-class-loop-scope",
        ),
        pytest.param(
            "from mode_helper import apply_mode\n\n"
            "def dispatch(first, second, callback):\n"
            "    if first is not None:\n"
            "        dispatch(None, first, callback)\n"
            "    if second is not None:\n"
            "        callback(second)\n\n"
            "def pytest_sessionstart(session):\n"
            "    dispatch(session, None, apply_mode)\n",
            _MARKED,
            {"mode_helper.py": "def apply_mode(session):\n    session.config.option.asyncio_mode = 'strict'\n"},
            0,
            id="recursive-helper-shifts-tainted-parameter-position",
        ),
        pytest.param(
            "from pytest import fixture as fx\nfrom guard_helper import verify\n\n"
            "@fx(autouse=True)\ndef enforce_mark(request):\n    verify(request)\n",
            _MARKED,
            {
                "guard_helper.py": (
                    "def verify(request):\n    assert any(m.name == 'asyncio' for m in getattr(request.function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="aliased-pytest-fixture-decorator",
        ),
        pytest.param(
            'pytest_plugins = ["plugin_stores"]\n',
            _MARKED,
            {
                "plugin_stores.py": (
                    "import pytest\nfrom external_pool import open_pool\n\n"
                    "@pytest.fixture\ndef pool_mode(request):\n    return getattr(request, 'param', False)\n\n"
                    "@pytest.fixture\ndef db_pool(pool_mode):\n    return open_pool(autocommit=pool_mode)\n"
                )
            },
            1,
            id="plugin-fixture-getattr-request-param-stays-active",
        ),
        pytest.param(
            "import pytest\nfrom cfg_helper import inspect_cfg\n\n"
            "@pytest.fixture(autouse=True)\ndef enforce_cfg(pytestconfig):\n    inspect_cfg(pytestconfig)\n",
            _MARKED,
            {"cfg_helper.py": ("def inspect_cfg(config):\n    config.option.asyncio_mode = 'strict'\n")},
            0,
            id="pytestconfig-fixture-forwarding-abstains",
        ),
    ],
)
def test_hardened_hook_and_fixture_analysis(
    tmp_path: Path, conftest: str, source: str, extra_files: dict[str, str], findings: int
) -> None:
    config = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\npythonpath = ["."]\n'
    assert len(_analyze(tmp_path, source, config=config, conftest=conftest, extra_files=extra_files)) == findings
