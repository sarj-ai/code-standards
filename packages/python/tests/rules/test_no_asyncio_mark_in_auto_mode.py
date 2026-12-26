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
        pytest.param(
            _MARKED.replace("asyncio\n", "asyncio(loop_factories=None)\n"),
            f"import pytest\n\n\n{_TEST}",
            id="explicit-none-loop-factories",
        ),
        pytest.param(
            _MARKED.replace("asyncio\n", "asyncio(loop_scope=None, loop_factories=None)\n"),
            f"import pytest\n\n\n{_TEST}",
            id="explicit-none-loop-scope-and-factories",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestReply:\n    @staticmethod\n    @pytest.mark.asyncio\n"
            "    async def test_reply():\n        pass\n",
            "import pytest\n\n\nclass TestReply:\n    @staticmethod\n    async def test_reply():\n        pass\n",
            id="staticmethod-test",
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
            "import pytest\n\n\nclass TestReply:\n    @pytest.mark.asyncio\n"
            "    async def test_reply(self):\n        pass\n\n\nTestReply.test_reply.__test__ = False\n",
            id="qualified-method-opts-out-of-collection",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestOuter:\n    class TestInner:\n        @pytest.mark.asyncio\n"
            "        async def test_reply(self):\n            pass\n\n\nTestOuter.TestInner.__test__ = False\n",
            id="qualified-nested-class-opts-out-of-collection",
        ),
        pytest.param(
            f"if True:\n    __test__ = False\n{_MARKED}",
            id="conditional-module-opts-out-of-collection",
        ),
        pytest.param(
            "import pytest\n\n\nclass TestReply:\n    if True:\n        __test__ = False\n\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="conditional-class-opts-out-of-collection",
        ),
        pytest.param(
            "import pytest\n\n\n@pytest.mark.asyncio\nasync def test_shared():\n    pass\n\n\n"
            "@pytest.mark.asyncio(loop_scope='class')\nclass TestGrouped:\n    test_one = test_shared\n",
            id="class-body-assigns-shared-test-function",
        ),
        pytest.param(
            "import pytest\nfrom app.registry import register_test\n\n\n"
            "@pytest.mark.asyncio\nasync def test_reply():\n    pass\n\n\n"
            "class TestReg:\n    register_test(test_reply)\n",
            id="class-body-expr-passes-test-function-to-helper",
        ),
        pytest.param(
            "import pytest\nfrom app.registry import register_test\n\n\n"
            "class TestReply:\n    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n\n"
            "    register_test(test_reply)\n",
            id="class-body-expr-passes-own-test-method-to-helper",
        ),
        pytest.param(
            "import pytest\nfrom app.registry import register_test\n\n\n"
            "class TestReply:\n    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n\n"
            "    _ = register_test(test_reply)\n",
            id="class-body-assign-passes-own-test-method-to-helper",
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
            "import pytest\n\nfrom . import cases_helper\n\n\n"
            "@pytest.mark.parametrize('value', [cases_helper.SESSION_CASE])\n"
            "@pytest.mark.asyncio\nasync def test_reply(value):\n    assert value == 1\n",
            id="parametrize-imported-attr-case",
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
            "import pytest\n\n\nclass TestBase:\n    @pytest.mark.asyncio\n"
            "    async def test_isolated(self):\n        pass\n\n\n"
            "Base = TestBase\n\n\n"
            "class TestScoped(Base):\n    pytestmark = pytest.mark.asyncio(loop_scope='class')\n\n"
            "    async def test_shared(self):\n        pass\n",
            id="class-subclassed-through-alias",
        ),
        pytest.param(
            f"import pytest\n\n\n@pytest.mark.anyio\n@pytest.mark.asyncio\n{_TEST}",
            id="stacked-anyio-mark",
        ),
        pytest.param(
            f"import pytest\n\n\n@pytest.mark.asyncio(loop_scope='session')\n@pytest.mark.asyncio\n{_TEST}",
            id="stacked-scoped-and-bare-asyncio-mark",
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
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = ["-o", "asyncio_mode=strict"]\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "--override-ini=asyncio_mode=strict"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-oasyncio_mode=strict"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-vo asyncio_mode=strict"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-voasyncio_mode=strict"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-qp no:asyncio"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-qpno:asyncio"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = \'"unclosed\'\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest]\nasyncio_mode = "auto"\n[tool.pytest.ini_options]\naddopts = "-q"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest]\nasyncio_mode = "strict"\n[tool.pytest.ini_options]\nasyncio_mode = "auto"\n',
        ),
        (
            "pyproject.toml",
            '[tool.pytest]\naddopts = "-ra"\n[tool.pytest.ini_options]\nasyncio_mode = "auto"\n',
        ),
        ("pyproject.toml", "[tool.pytest.ini_options\n"),
        ("pytest.toml", '[pytest.ini_options]\nasyncio_mode = "auto"\n'),
        (".pytest.toml", '[pytest.ini_options]\nasyncio_mode = "auto"\n'),
        ("pytest.ini", ""),
        ("tox.ini", "[pytest]\nasyncio_mode = strict\n"),
    ],
    ids=[
        "no-mode",
        "overridden",
        "override-ini-separate",
        "override-ini-long",
        "override-ini-attached",
        "bundled-short-flag-vo-separate",
        "bundled-short-flag-vo-attached",
        "bundled-short-flag-qp-separate",
        "bundled-short-flag-qp-attached",
        "unparsed-addopts-disables-auto",
        "both-tool-pytest-and-nonempty-ini-options-abstains",
        "native-tool-pytest-strict-overrides-ini-options",
        "native-tool-pytest-without-mode-overrides-ini-options",
        "malformed",
        "pytest-toml-does-not-unwrap-ini-options",
        "dot-pytest-toml-does-not-unwrap-ini-options",
        "empty-pytest-ini",
        "strict",
    ],
)
def test_the_nearest_configuration_decides(tmp_path: Path, name: str, config: str) -> None:
    (tmp_path / "pyproject.toml").write_text(_AUTO, encoding="utf-8")
    package = tmp_path / "package"
    package.mkdir()
    assert _analyze(package, config=config, config_name=name) == []


@pytest.mark.parametrize(
    "addopts",
    [
        pytest.param("--ignore=tests/legacy_asyncio", id="ignore-path"),
        pytest.param("-nauto", id="xdist-nauto"),
        pytest.param("-- -o asyncio_mode=strict", id="after-double-dash"),
    ],
)
def test_addopts_unrelated_options_do_not_blind_auto_mode(tmp_path: Path, addopts: str) -> None:
    config = f'[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "{addopts}"\n'
    assert len(_analyze(tmp_path, config=config)) == 1


def test_stacked_duplicate_bare_asyncio_marks_are_both_reported_and_fixed(tmp_path: Path) -> None:
    before = f"import pytest\n\n\n@pytest.mark.asyncio\n@pytest.mark.asyncio\n{_TEST}"
    after = f"import pytest\n\n\n{_TEST}"
    findings = _analyze(tmp_path, before)
    assert len(findings) == 2
    assert apply_fixes(before, [fix for finding in findings for fix in finding.fixes]) == after
    assert _analyze(tmp_path, after) == []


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
            1,
            id="module-global-safe-mark-constant-still-reports",
        ),
        pytest.param(
            "import pytest\n\nTIMEOUT = pytest.mark.timeout(120)\nTIMEOUT = get_mark()\n\n"
            "def pytest_collection_modifyitems(items):\n    for item in items:\n        item.add_marker(TIMEOUT)\n",
            0,
            id="reassigned-module-global-mark-stays-conservative",
        ),
        pytest.param(
            "import asyncio\n\n"
            "def pytest_asyncio_loop_factories(item):\n"
            "    if item.path.name == 'test_fast.py':\n"
            "        return {'fast': FastLoop}\n"
            "    return {'asyncio': asyncio.SelectorEventLoop}\n",
            1,
            id="loop-factories-hook-static-dict-still-reports",
        ),
        pytest.param(
            "import asyncio\n\n"
            "def pytest_asyncio_loop_factories(item):\n"
            "    if item.get_closest_marker('asyncio') is not None:\n"
            "        return {'fast': FastLoop}\n"
            "    return {'asyncio': asyncio.SelectorEventLoop}\n",
            0,
            id="loop-factories-hook-reading-asyncio-mark-abstains",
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
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def explicit(self, request):\n"
            "        assert marked(request.function)\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert True\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="class-autouse-fixture-passes-request-function-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @pytest.fixture\n"
            "    def explicit(self, request):\n"
            "        assert marked(request.node)\n\n"
            "    @pytest.mark.usefixtures('explicit')\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert True\n",
            {
                "marker_reader.py": (
                    "def marked(node):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(node.obj, 'pytestmark', ()))\n"
                )
            },
            0,
            id="class-usefixtures-fixture-passes-request-node-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def remember(self, request):\n"
            "        self._fn = request.function\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert marked(self._fn)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="class-fixture-stores-request-function-on-self",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestOuter:\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def explicit(self, request):\n"
            "        assert marked(request.function)\n\n"
            "    class TestInner:\n"
            "        @pytest.mark.asyncio\n"
            "        async def test_log(self):\n"
            "            assert True\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="nested-test-class-outer-fixture-passes-request-function",
        ),
        pytest.param(
            "",
            "import pytest\nfrom external_logger import record\n\n"
            "class TestLog:\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def log_name(self, request):\n"
            "        record(request.node.name, getattr(request, 'param', None))\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert True\n",
            {},
            1,
            id="class-autouse-fixture-only-reads-pure-request-attrs-still-flags",
        ),
        pytest.param(
            "import pytest\n\n@pytest.fixture\ndef subject(request):\n    return request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="conftest-fixture-returns-request-function-to-test",
        ),
        pytest.param(
            "import pytest\n\n@pytest.fixture\ndef subject(request):\n    yield request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="conftest-fixture-yields-request-function-to-test",
        ),
        pytest.param(
            "import pytest\n\n@pytest.fixture\ndef get_subject(request):\n    return lambda: request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(get_subject):\n"
            "    assert marked(get_subject())\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="conftest-fixture-returns-lambda-exposing-request-function",
        ),
        pytest.param(
            'pytest_plugins = ["fx_plugin"]\n',
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "fx_plugin.py": ("import pytest\n\n@pytest.fixture\ndef subject(request):\n    return request.node\n"),
                "marker_reader.py": (
                    "def marked(node):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(node.obj, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="plugin-fixture-returns-request-node-to-test",
        ),
        pytest.param(
            "",
            "import pytest\nfrom tests.fx_local import subject\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "tests/fx_local.py": (
                    "import pytest\n\n@pytest.fixture\ndef subject(request):\n    return request.function\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="test-directly-imports-local-request-carrying-fixture",
        ),
        pytest.param(
            "import pytest\n\n@pytest.fixture\ndef subject(request):\n    return request.function\n",
            _MARKED,
            {},
            1,
            id="conftest-request-fixture-unused-by-test-still-flags",
        ),
        pytest.param(
            "import pytest\n\n@pytest.fixture\ndef test_label(request):\n    return request.node.name\n",
            "import pytest\nfrom external_logger import record\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(test_label):\n"
            "    record(test_label)\n",
            {},
            1,
            id="conftest-fixture-returning-request-node-name-still-flags",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "def setup_function(function):\n"
            "    assert marked(function)\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log():\n"
            "    assert True\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="xunit-setup-function-passes-function-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    def setup_method(self, method):\n"
            "        assert marked(method)\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert True\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="xunit-setup-method-passes-method-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @classmethod\n"
            "    def setup_class(cls):\n"
            "        assert marked(cls)\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert True\n",
            {
                "marker_reader.py": (
                    "def marked(cls):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(cls, 'pytestmark', ()))\n"
                )
            },
            0,
            id="xunit-setup-class-passes-cls-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\n\n"
            "def setup_function():\n"
            "    pass\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log():\n"
            "    assert True\n",
            {},
            1,
            id="xunit-setup-function-without-params-still-flags",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_reply():\n"
            "    assert marked(test_reply)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-passes-own-function-name-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_reply():\n"
            "    assert True\n\n"
            "def test_checks_mark():\n"
            "    assert marked(test_reply)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="sibling-test-passes-test-name-to-helper",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        assert marked(self.test_log)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-method-passes-self-test-method-to-helper",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.fixture(autouse=True)\n"
            "def check_match(request):\n"
            "    match request.node:\n"
            "        case node:\n"
            "            assert marked(node)\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(node):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(node.obj, 'pytestmark', ()))\n"
                )
            },
            0,
            id="taint-propagates-through-match-as",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "async def _pass(req):\n"
            "    return req.function\n\n"
            "@pytest.fixture(autouse=True)\n"
            "async def check_await(request):\n"
            "    fn = await _pass(request)\n"
            "    assert marked(fn)\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="taint-propagates-through-await",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "def _guard(request):\n"
            "    assert marked(request.function)\n\n"
            "guard = pytest.fixture(autouse=True)(_guard)\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="non-decorator-fixture-registration-call",
        ),
        pytest.param(
            "import functools\nimport pytest\nfrom marker_reader import marked\n\n"
            "autouse_fx = functools.partial(pytest.fixture, autouse=True)\n\n"
            "@autouse_fx\n"
            "def guard(request):\n"
            "    assert marked(request.function)\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="functools-partial-fixture-decorator",
        ),
        pytest.param(
            "import pytest\n\ndef _noop():\n    return 1\n\nnoop = pytest.fixture(autouse=True)(_noop)\n",
            _MARKED,
            {},
            1,
            id="non-decorator-safe-fixture-still-flags",
        ),
        pytest.param(
            "import pytest\n\n"
            "_SEEN = []\n\n"
            "@pytest.fixture(autouse=True)\n"
            "def record(request):\n"
            "    _SEEN.append(request.function)\n",
            _MARKED,
            {},
            0,
            id="module-level-container-append-escapes-taint",
        ),
        pytest.param(
            "from checker import check_items\n\n"
            "class GuardPlugin:\n"
            "    def __init__(self, fn):\n"
            "        self._fn = fn\n"
            "        self._items = []\n"
            "        self._store = {}\n"
            "    def pytest_collection_modifyitems(self, items):\n"
            "        self._items += items\n"
            "        self._store['items'] = items\n"
            "    def pytest_collection_finish(self):\n"
            "        self._fn(self._items)\n\n"
            "def pytest_configure(config):\n"
            "    config.pluginmanager.register(GuardPlugin(check_items))\n",
            _MARKED,
            {
                "checker.py": (
                    "def check_items(items):\n"
                    "    for item in items:\n"
                    "        assert getattr(item.obj, 'pytestmark', ())\n"
                )
            },
            0,
            id="plugin-class-augassign-and-subscript-store-taint-self-attr",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def remember(self, request):\n"
            "        self._req = request\n\n"
            "    def _check(self):\n"
            "        assert marked(self._req.function)\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        self._check()\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-class-helper-method-uses-tainted-self-attr",
        ),
        pytest.param(
            "",
            "import pytest\nfrom marker_reader import marked\n\n"
            "class TestLog:\n"
            "    def _check(self):\n"
            "        assert marked(self.test_log)\n\n"
            "    @pytest.mark.asyncio\n"
            "    async def test_log(self):\n"
            "        self._check()\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="test-class-helper-method-passes-self-test-method",
        ),
        pytest.param(
            "import pytest\n\n"
            "@pytest.fixture\n"
            "def subject(request):\n"
            "    class Box:\n"
            "        fn = request.function\n"
            "    return Box()\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject.fn)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="fixture-returns-local-class-instance-capturing-request",
        ),
        pytest.param(
            "import pytest\n\n"
            "@pytest.fixture\n"
            "def safe_label(request):\n"
            "    class Label:\n"
            "        name = request.node.name\n"
            "    return Label()\n",
            "import pytest\nfrom external_logger import record\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(safe_label):\n"
            "    record(safe_label.name)\n",
            {},
            1,
            id="fixture-returns-local-class-capturing-pure-request-attr-still-flags",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "def _make_guard():\n"
            "    @pytest.fixture(autouse=True)\n"
            "    def _guard(request):\n"
            "        assert marked(request.function)\n"
            "    return _guard\n\n"
            "guard = _make_guard()\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="nested-fixture-factory-in-conftest",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "def autouse(fn):\n"
            "    return pytest.fixture(autouse=True)(fn)\n\n"
            "@autouse\n"
            "def guard(request):\n"
            "    assert marked(request.function)\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="helper-wrapping-pytest-fixture-decorator",
        ),
        pytest.param(
            "from tests.fx_defs import guard\n\nEXPORTED = (guard,)\n",
            _MARKED,
            {
                "tests/fx_defs.py": (
                    "import pytest\nfrom marker_reader import marked\n\n"
                    "def _guard(request):\n"
                    "    assert marked(request.function)\n\n"
                    "guard = pytest.fixture(autouse=True)(_guard)\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="conftest-imports-non-decorator-fixture-referenced-in-tuple",
        ),
        pytest.param(
            "",
            "import pytest\nfrom tests.fx_defs import guard\n\n"
            "EXPORTED = (guard,)\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_reply():\n"
            "    assert True\n",
            {
                "tests/fx_defs.py": (
                    "import pytest\nfrom marker_reader import marked\n\n"
                    "def _guard(request):\n"
                    "    assert marked(request.function)\n\n"
                    "guard = pytest.fixture(autouse=True)(_guard)\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="test-module-imports-non-decorator-fixture-referenced-in-tuple",
        ),
        pytest.param(
            "from order_helper import mark_order\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    opts = {'key': mark_order}\n"
            "    sorted(items, **opts)\n",
            _MARKED,
            {"order_helper.py": ("def mark_order(item):\n    return item.get_closest_marker('asyncio') is None\n")},
            0,
            id="sorted-with-kwargs-unpack-on-tainted-items",
        ),
        pytest.param(
            "from order_helper import mark_order\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    args = (mark_order, items)\n"
            "    list(map(*args))\n",
            _MARKED,
            {"order_helper.py": ("def mark_order(item):\n    return item.get_closest_marker('asyncio') is None\n")},
            0,
            id="map-with-starred-tainted-args",
        ),
        pytest.param(
            "from policy_mod import Policy\n\n"
            "_POLICY = Policy()\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    for item in items:\n"
            "        _POLICY.resolve(item)\n",
            _MARKED,
            {
                "policy_mod.py": (
                    "class Policy:\n"
                    "    def resolve(self, item):\n"
                    "        assert item.get_closest_marker('asyncio') is not None\n"
                )
            },
            0,
            id="imported-object-var-pure-method-name-with-tainted-arg",
        ),
        pytest.param(
            "from sorter_mod import Sorter\n\n"
            "_SORTER = Sorter()\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    items.sort(key=_SORTER.resolve)\n",
            _MARKED,
            {
                "sorter_mod.py": (
                    "class Sorter:\n"
                    "    def resolve(self, item):\n"
                    "        return item.get_closest_marker('asyncio') is None\n"
                )
            },
            0,
            id="imported-object-var-bound-method-callback-in-sort",
        ),
        pytest.param(
            "import operator\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    seen = set()\n"
            "    for item in items:\n"
            "        seen.add(item.name)\n"
            "    items.sort(key=operator.attrgetter('name'))\n",
            _MARKED,
            {},
            1,
            id="local-container-add-and-pure-attrgetter-callback-still-flags",
        ),
        pytest.param(
            "from tests.fixtures import guard\n\nEXPORTED = (guard,)\n",
            _MARKED,
            {
                "tests/fixtures/__init__.py": "from .guards import guard as guard\n",
                "tests/fixtures/guards.py": (
                    "import pytest\nfrom marker_reader import marked\n\n"
                    "@pytest.fixture(autouse=True)\n"
                    "def guard(request):\n"
                    "    assert marked(request.function)\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="barrel-reexported-fixture-in-conftest",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.fixture(autouse=True)\n"
            "def check(request):\n"
            "    nodes = []\n"
            "    nodes.append(request.function)\n"
            "    assert marked(nodes[0])\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="local-container-append-propagates-taint",
        ),
        pytest.param(
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.fixture(autouse=True)\n"
            "def check(request):\n"
            "    nodes = []\n"
            "    nodes += [request.function]\n"
            "    assert marked(nodes[0])\n",
            _MARKED,
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="local-container-augassign-propagates-taint",
        ),
        pytest.param(
            "import pytest\n\n"
            "SUBJECT_NAME = 'subject'\n\n"
            "@pytest.fixture(name=SUBJECT_NAME)\n"
            "def _make_subject(request):\n"
            "    return request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="const-string-name-on-request-carrying-fixture",
        ),
        pytest.param(
            "import pytest\n\n"
            "def _name():\n"
            "    return 'subject'\n\n"
            "@pytest.fixture(name=_name())\n"
            "def _make_subject(request):\n"
            "    return request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="dynamic-name-on-request-carrying-fixture-abstains",
        ),
        pytest.param(
            "import pytest\n\n"
            "def _name():\n"
            "    return 'value'\n\n"
            "@pytest.fixture(name=_name())\n"
            "def _make_value():\n"
            "    return 1\n",
            _MARKED,
            {},
            1,
            id="dynamic-name-on-non-request-fixture-still-flags",
        ),
        pytest.param(
            "from sorter_mod import Sorter\n\n"
            "_SORTER = Sorter()\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    _SORTER.sort(items)\n",
            _MARKED,
            {
                "sorter_mod.py": (
                    "class Sorter:\n"
                    "    def sort(self, items):\n"
                    "        for item in items:\n"
                    "            assert item.get_closest_marker('asyncio') is not None\n"
                )
            },
            0,
            id="imported-object-var-sort-with-tainted-arg",
        ),
        pytest.param(
            "from checker_mod import Checker\n\n"
            "_CHECKER = Checker()\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    for item in items:\n"
            "        _CHECKER.get_verbosity(item)\n",
            _MARKED,
            {
                "checker_mod.py": (
                    "class Checker:\n"
                    "    def get_verbosity(self, item):\n"
                    "        assert item.get_closest_marker('asyncio') is not None\n"
                )
            },
            0,
            id="imported-object-var-get-verbosity-with-tainted-arg",
        ),
        pytest.param(
            "from tests.fixtures import guard\n\nEXPORTED = (guard,)\n",
            _MARKED,
            {
                "tests/fixtures/__init__.py": "from . import guards\n\nguard = guards.guard\n",
                "tests/fixtures/guards.py": (
                    "import pytest\nfrom marker_reader import marked\n\n"
                    "@pytest.fixture(autouse=True)\n"
                    "def guard(request):\n"
                    "    assert marked(request.function)\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="barrel-attribute-assigned-fixture-reexport",
        ),
        pytest.param(
            "from tests.helpers import apply_org_hooks\n\n"
            "def pytest_collection_modifyitems(config, items):\n"
            "    apply_org_hooks(config, items)\n",
            _MARKED,
            {
                "tests/helpers.py": (
                    "from external_lib import run_policy\n\n"
                    "def apply_org_hooks(config, items):\n"
                    "    run_policy(config, items)\n"
                )
            },
            0,
            id="one-hop-local-helper-forwards-tainted-items-to-external-lib",
        ),
        pytest.param(
            "from tests.helpers import tag_slow\n\ndef pytest_collection_modifyitems(items):\n    tag_slow(items)\n",
            _MARKED,
            {
                "tests/helpers.py": (
                    "import pytest\n\n"
                    "def tag_slow(items):\n"
                    "    for item in items:\n"
                    "        item.add_marker(pytest.mark.slow)\n"
                )
            },
            1,
            id="one-hop-clean-local-helper-still-flags",
        ),
        pytest.param(
            "from tests.fixtures_impl import req_provider as my_req\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(my_req):\n"
            "    assert marked(my_req)\n",
            {
                "tests/fixtures_impl.py": (
                    "import pytest\n\n@pytest.fixture\ndef req_provider(request):\n    return request.function\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="aliased-request-carrying-fixture-propagates-alias",
        ),
        pytest.param(
            "import pytest\nfrom audit_lib import with_request_audit\n\n"
            "@with_request_audit\n"
            "@pytest.fixture(autouse=True)\n"
            "def guard(request):\n"
            "    pass\n",
            _MARKED,
            {},
            0,
            id="stacked-unknown-decorator-on-fixture-abstains",
        ),
        pytest.param(
            "import pytest\n\n"
            "OPTS = {'name': 'subject'}\n\n"
            "@pytest.fixture(**OPTS)\n"
            "def _impl(request):\n"
            "    return request.function\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(subject):\n"
            "    assert marked(subject)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="fixture-kwargs-unpack-name-abstains",
        ),
        pytest.param(
            "import pytest\n\n"
            "def _impl(request):\n"
            "    return request.function\n\n"
            "guard = pytest.fixture(name='real_req')(_impl)\n",
            "import pytest\nfrom marker_reader import marked\n\n"
            "@pytest.mark.asyncio\n"
            "async def test_log(real_req):\n"
            "    assert marked(real_req)\n",
            {
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                )
            },
            0,
            id="non-decorator-fixture-outer-name-kwarg",
        ),
        pytest.param(
            "import pytest\nfrom external_marks import CASE_MARKS\n\n"
            "def pytest_generate_tests(metafunc):\n"
            "    metafunc.parametrize('x', [pytest.param(1, marks=CASE_MARKS)])\n",
            _MARKED,
            {},
            0,
            id="conftest-pytest-param-unknown-marks-abstains",
        ),
        pytest.param(
            "import pytest\n\n"
            "class _State:\n"
            "    current = None\n\n"
            "@pytest.fixture(autouse=True)\n"
            "def capture(request):\n"
            "    _State.current = request\n",
            _MARKED,
            {},
            0,
            id="class-attribute-taint-escape-abstains",
        ),
        pytest.param(
            "import functools\nfrom external_check import check_item\n\n"
            "def _fold(acc, item):\n"
            "    return check_item(item)\n\n"
            "def pytest_collection_modifyitems(items):\n"
            "    functools.reduce(_fold, items, None)\n",
            _MARKED,
            {},
            0,
            id="functools-reduce-local-callback-calling-external-helper",
        ),
        pytest.param(
            "from tests.fixtures import bad_fix\n\nEXPORTED = (bad_fix,)\n",
            _MARKED,
            {
                "tests/fixtures/__init__.py": ("from tests.fixtures_impl import bad_fix as _bad\n\nbad_fix = _bad\n"),
                "tests/fixtures_impl.py": (
                    "import pytest\nfrom marker_reader import marked\n\n"
                    "@pytest.fixture(autouse=True)\n"
                    "def bad_fix(request):\n"
                    "    assert marked(request.function)\n"
                ),
                "marker_reader.py": (
                    "def marked(function):\n"
                    "    return any(mark.name == 'asyncio' for mark in getattr(function, 'pytestmark', ()))\n"
                ),
            },
            0,
            id="barrel-local-alias-fixture-reexport",
        ),
    ],
)
def test_hardened_hook_and_fixture_analysis(
    tmp_path: Path, conftest: str, source: str, extra_files: dict[str, str], findings: int
) -> None:
    config = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\npythonpath = ["."]\n'
    assert len(_analyze(tmp_path, source, config=config, conftest=conftest, extra_files=extra_files)) == findings


def test_sibling_directory_subclass_under_config_root_abstains(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(_AUTO, encoding="utf-8")
    base_dir = tmp_path / "tests" / "base"
    scoped_dir = tmp_path / "tests" / "scoped"
    base_dir.mkdir(parents=True)
    scoped_dir.mkdir(parents=True)
    base_test = base_dir / "test_base.py"
    base_test.write_text(
        "import pytest\n\n\nclass TestBase:\n    @pytest.mark.asyncio\n    async def test_isolated(self):\n        assert True\n",
        encoding="utf-8",
    )
    (scoped_dir / "test_scoped.py").write_text(
        "import pytest\nfrom tests.base.test_base import TestBase\n\n"
        "class TestScoped(TestBase):\n"
        "    pytestmark = pytest.mark.asyncio(loop_scope='class')\n",
        encoding="utf-8",
    )
    assert analyze([NoAsyncioMarkInAutoMode.id], [base_test]) == []


@pytest.mark.parametrize(
    ("plugin_source", "findings"),
    [
        pytest.param("import pytest\n\n@pytest.fixture\ndef sample():\n    return 1\n", 1, id="clean-editable-plugin"),
        pytest.param(
            "def pytest_sessionstart(session):\n    session.config.option.asyncio_mode = 'strict'\n",
            0,
            id="unsafe-editable-plugin",
        ),
    ],
)
def test_uv_sources_editable_path_plugin_resolution(tmp_path: Path, plugin_source: str, findings: int) -> None:
    lib_dir = tmp_path / "libraries" / "conv" / "conv_pkg"
    lib_dir.mkdir(parents=True)
    (lib_dir / "conftest.py").write_text(plugin_source, encoding="utf-8")
    app_dir = tmp_path / "products" / "app"
    app_dir.mkdir(parents=True)
    config = (
        '[tool.uv.sources]\nconv-pkg = { path = "../../libraries/conv", editable = true }\n\n'
        '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
    )
    conftest = 'pytest_plugins = ["conv_pkg.conftest"]\n'
    assert len(_analyze(app_dir, config=config, conftest=conftest)) == findings
