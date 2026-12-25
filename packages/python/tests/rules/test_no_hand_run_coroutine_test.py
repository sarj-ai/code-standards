from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint._fixes import apply_fixes
from sarj_python_lint.rule_base import Severity
from sarj_python_lint.rules.no_hand_run_coroutine_test import NoHandRunCoroutineTest


if TYPE_CHECKING:
    from pathlib import Path

    from sarj_python_lint.rule_base import Diagnostic


_AUTO: Final = '[tool.pytest.ini_options]\nasyncio_mode = "auto"\n'
_HAND_RUN: Final = """\
import asyncio

from app.reply import reply


def test_reply() -> None:
    async def run() -> None:
        assert await reply("Sara") == "Hello Sara"

    asyncio.run(run())
"""
_ASYNC_TEST: Final = """\
import asyncio

from app.reply import reply


async def test_reply() -> None:
    assert await reply("Sara") == "Hello Sara"
"""


def _analyze(
    root: Path,
    source: str = _HAND_RUN,
    *,
    config: str = _AUTO,
    config_name: str = "pyproject.toml",
    conftest: str = "",
    filename: str = "test_reply.py",
) -> list[Diagnostic]:
    tests = root / "tests"
    tests.mkdir(exist_ok=True)
    (root / config_name).write_text(config, encoding="utf-8")
    (tests / "conftest.py").write_text(conftest, encoding="utf-8")
    target = tests / filename
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([NoHandRunCoroutineTest.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(NoHandRunCoroutineTest, analyze) == 4


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_HAND_RUN, _ASYNC_TEST, id="plain"),
        pytest.param(
            _HAND_RUN.replace("\n", "\r\n"),
            _ASYNC_TEST.replace("\n", "\r\n"),
            id="crlf",
        ),
        pytest.param(
            _HAND_RUN.rstrip("\n"),
            _ASYNC_TEST.rstrip("\n"),
            id="no-trailing-newline",
        ),
        pytest.param(
            "import asyncio\nimport pytest\n\n\n@pytest.mark.parametrize('name', ['مرحبا', 'أهلا'])\n"
            "def test_reply(name: str) -> None:\n    async def run() -> None:\n"
            "        # Arabic comment: مرحبا\n        assert await reply(name)\n\n    asyncio.run(run())\n",
            "import asyncio\nimport pytest\n\n\n@pytest.mark.parametrize('name', ['مرحبا', 'أهلا'])\n"
            "async def test_reply(name: str) -> None:\n"
            "    # Arabic comment: مرحبا\n    assert await reply(name)\n",
            id="parametrize-and-non-ascii",
        ),
        pytest.param(
            "from asyncio import run\n\n\ndef test_reply() -> None:\n    async def scenario():\n"
            "        assert await reply()\n\n    run(scenario())\n",
            "from asyncio import run\n\n\nasync def test_reply() -> None:\n    assert await reply()\n",
            id="imported-run",
        ),
        pytest.param(
            "import asyncio\n\n\nclass TestReply:\n    def test_reply(self) -> None:\n"
            "        async def run() -> None:\n            assert await reply()\n\n        asyncio.run(run())\n",
            "import asyncio\n\n\nclass TestReply:\n    async def test_reply(self) -> None:\n"
            "        assert await reply()\n",
            id="class-method",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(\n    tmp_path,\n) -> None:\n"
            '    """Keep outer docstring."""\n\n    async def run() -> None:\n'
            "        assert tmp_path\n\n    asyncio.run(run())\n",
            "import asyncio\n\n\nasync def test_reply(\n    tmp_path,\n) -> None:\n"
            '    """Keep outer docstring."""\n\n    assert tmp_path\n',
            id="multiline-signature-and-outer-docstring",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        if ready:\n            return\n        assert await reply()\n\n    asyncio.run(run())\n",
            "import asyncio\n\n\nasync def test_reply() -> None:\n"
            "    if ready:\n        return\n    assert await reply()\n",
            id="bare-return-inside-inner",
        ),
        pytest.param(
            "import asyncio\nfrom dataclasses import dataclass\n\n\ndef test_reply() -> None:\n"
            "    async def run() -> None:\n        @dataclass\n        class Box:\n            x: int\n"
            "        assert Box(1).x == 1\n\n    asyncio.run(run())\n",
            "import asyncio\nfrom dataclasses import dataclass\n\n\nasync def test_reply() -> None:\n"
            "    @dataclass\n    class Box:\n        x: int\n"
            "    assert Box(1).x == 1\n",
            id="decorated-first-statement-in-inner",
        ),
    ],
)
def test_rewrites_hand_run_coroutine_test(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ810", Severity.WARNING)
    assert apply_fixes(before, finding.fixes) == after
    assert _analyze(tmp_path, after) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            _HAND_RUN.replace("async def run() -> None:\n", "async def run() -> None:  # inner\n"),
            id="comment-on-inner-def",
        ),
        pytest.param(
            _HAND_RUN.replace("async def run() -> None:\n", "async def run() -> None:  # inner\n").replace("\n", "\r"),
            id="cr-only-comment-on-inner-def",
        ),
        pytest.param(
            _HAND_RUN.replace("asyncio.run(run())\n", "# run loop\n    asyncio.run(run())\n"),
            id="comment-before-asyncio-run",
        ),
        pytest.param(
            _HAND_RUN.replace("asyncio.run(run())\n", "asyncio.run(run())  # keep\n"),
            id="comment-on-asyncio-run",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            '        text = """hello\nworld"""\n        assert text\n\n    asyncio.run(run())\n',
            id="multiline-string-in-inner",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None: await reply()\n\n"
            "    asyncio.run(run())\n",
            id="single-line-inner",
        ),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
    assert finding.code == "SARJ810"
    assert finding.fixes == ()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> str:\n"
            '        return await reply("Sara")\n\n    assert asyncio.run(run()) == "Hello Sara"\n',
            id="assert-after-run",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    setup = 1\n"
            "    async def run() -> None:\n        assert setup == 1\n\n    asyncio.run(run())\n",
            id="statement-before-inner",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n    assert True\n",
            id="statement-after-run",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run(name: str = 'Sara') -> None:\n"
            "        assert await reply(name)\n\n    asyncio.run(run())\n",
            id="inner-has-defaulted-parameter",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run(), debug=True)\n",
            id="asyncio-run-has-keywords",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run():\n"
            "        return 1\n\n    asyncio.run(run())\n",
            id="inner-returns-value",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> object:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n",
            id="inner-non-none-return-annotation",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        yield 1\n\n    asyncio.run(run())\n",
            id="inner-yields",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        nonlocal x\n        x = 2\n\n    asyncio.run(run())\n",
            id="inner-uses-nonlocal",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        global x\n        x = 2\n\n    asyncio.run(run())\n",
            id="inner-global-conflicts-with-param",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        x = 2\n        assert x == 2\n\n    asyncio.run(run())\n",
            id="inner-rebinds-test-param",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        assert run.__name__ == 'run'\n\n    asyncio.run(run())\n",
            id="inner-references-itself",
        ),
        pytest.param(
            "import asyncio\nfrom hypothesis import given, strategies as st\n\n\n@given(name=st.text())\n"
            "def test_reply(name: str) -> None:\n    async def run() -> None:\n"
            "        assert await reply(name)\n\n    asyncio.run(run())\n",
            id="hypothesis-given",
        ),
        pytest.param(
            "import asyncio\nimport unittest\n\n\nclass TestReply(unittest.TestCase):\n"
            "    def test_reply(self) -> None:\n        async def run() -> None:\n"
            "            assert await reply()\n\n        asyncio.run(run())\n",
            id="unittest-testcase-subclass",
        ),
        pytest.param(
            "import asyncio\n\n\nclass TestReply:\n    __test__ = False\n\n    def test_reply(self) -> None:\n"
            "        async def run() -> None:\n            assert await reply()\n\n        asyncio.run(run())\n",
            id="dunder-test-false-class",
        ),
        pytest.param(
            "import asyncio\n\n\nclass TestReply:\n    def __init__(self) -> None:\n        pass\n\n"
            "    def test_reply(self) -> None:\n        async def run() -> None:\n"
            "            assert await reply()\n\n        asyncio.run(run())\n",
            id="class-with-init",
        ),
        pytest.param(
            "import asyncio\n\n\nclass TestReply(metaclass=Meta):\n    def test_reply(self) -> None:\n"
            "        async def run() -> None:\n            assert await reply()\n\n        asyncio.run(run())\n",
            id="class-with-metaclass",
        ),
        pytest.param(
            f"{_HAND_RUN}\n\ndef test_caller() -> None:\n    test_reply()\n",
            id="test-called-directly",
        ),
        pytest.param(
            f"{_HAND_RUN}\ntest_reply.__test__ = False\n",
            id="function-opted-out",
        ),
        pytest.param(
            "import asyncio\nimport pytest\n\n\n@pytest.mark.anyio\n"
            "def test_reply() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n",
            id="anyio-mark",
        ),
        pytest.param(
            "import asyncio\nimport pytest\n\n\n"
            "@pytest.mark.parametrize('x', [pytest.param(1, marks=pytest.mark.asyncio(loop_scope='session'))])\n"
            "def test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        assert x == 1\n\n    asyncio.run(run())\n",
            id="parametrize-scoped-asyncio-mark",
        ),
        pytest.param(
            "import asyncio\nimport pytest\nfrom pytest import mark\n\n\n"
            "@pytest.mark.parametrize('x', [pytest.param(1, marks=mark.asyncio(loop_scope='session'))])\n"
            "def test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        assert x == 1\n\n    asyncio.run(run())\n",
            id="parametrize-from-pytest-import-mark",
        ),
        pytest.param(
            "import asyncio\nimport pytest\n\nSESSION = pytest.mark.asyncio(loop_scope='session')\n\n\n"
            "@pytest.mark.parametrize('x', [pytest.param(1, marks=SESSION)])\n"
            "def test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        assert x == 1\n\n    asyncio.run(run())\n",
            id="parametrize-aliased-mark",
        ),
        pytest.param(
            "import asyncio\nimport pytest\n\npytestmark = pytest.mark.asyncio(loop_scope='module')\n\n\n"
            "def test_reply() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n",
            id="module-scoped-asyncio-mark",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(asyncio) -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n",
            id="shadowed-asyncio-param",
        ),
        pytest.param(
            "from asyncio import run\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    run(run())\n",
            id="inner-shadows-imported-run",
        ),
        pytest.param(
            "import asyncio\n\n\ndef helper() -> None:\n    async def run() -> None:\n"
            "        assert await reply()\n\n    asyncio.run(run())\n",
            id="not-a-test",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply() -> None:\n    async def run() -> None:\n"
            "        assert 'x' not in locals()\n\n    asyncio.run(run())\n",
            id="inspects-locals",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        assert 'x' not in vars()\n\n    asyncio.run(run())\n",
            id="inspects-vars",
        ),
        pytest.param(
            "import asyncio\n\n\ndef test_reply(x: int) -> None:\n    async def run() -> None:\n"
            "        assert 'x' not in dir()\n\n    asyncio.run(run())\n",
            id="inspects-dir",
        ),
        pytest.param(
            "import asyncio\n\n\nclass TestReply:\n    def test_reply(self) -> None:\n"
            "        async def run() -> None:\n            super()\n\n        asyncio.run(run())\n",
            id="zero-arg-super",
        ),
    ],
)
def test_keeps_non_matching_shapes(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


def test_ignores_non_test_helper_modules_under_tests(tmp_path: Path) -> None:
    assert _analyze(tmp_path, _HAND_RUN, filename="helpers.py") == []


@pytest.mark.parametrize(
    ("name", "config"),
    [
        ("pyproject.toml", '[tool.pytest.ini_options]\nasyncio_mode = "strict"\n'),
        (
            "pyproject.toml",
            '[tool.pytest.ini_options]\nasyncio_mode = "auto"\nasyncio_default_test_loop_scope = "session"\n',
        ),
        ("pyproject.toml", '[tool.pytest.ini_options]\nasyncio_mode = "auto"\naddopts = "-p no:asyncio"\n'),
        ("pytest.ini", ""),
    ],
    ids=["strict", "session-loop-scope", "disabled-plugin", "empty-ini"],
)
def test_respects_pytest_configuration(tmp_path: Path, name: str, config: str) -> None:
    assert _analyze(tmp_path, config=config, config_name=name) == []


@pytest.mark.parametrize(
    ("conftest", "findings"),
    [
        pytest.param("item.get_closest_marker('asyncio')", 0, id="reads-asyncio-mark"),
        pytest.param("item.get_closest_marker('anyio')", 0, id="reads-anyio-mark"),
        pytest.param("item.add_marker(pytest.mark.anyio)", 0, id="adds-anyio-mark"),
        pytest.param("item.add_marker(marker=pytest.mark.asyncio(loop_scope='session'))", 0, id="adds-marker-keyword"),
        pytest.param("def pytest_pyfunc_call(pyfuncitem):\n    return None\n", 0, id="custom-pyfunc-call"),
        pytest.param(
            "def pytest_asyncio_loop_factories(item):\n    return {'virtual-time': VirtualTimeLoop}\n",
            0,
            id="custom-loop-factories",
        ),
        pytest.param(
            "@pytest.fixture(scope='session')\ndef event_loop_policy():\n    return CustomPolicy()\n",
            0,
            id="custom-loop-policy",
        ),
        pytest.param("(", 0, id="malformed-conftest"),
        pytest.param("item.get_closest_marker('slow')", 1, id="unrelated-mark"),
    ],
)
def test_respects_conftest_hooks(tmp_path: Path, conftest: str, findings: int) -> None:
    assert len(_analyze(tmp_path, conftest=conftest)) == findings


@pytest.mark.parametrize(
    ("source", "conftest"),
    [
        pytest.param(
            _HAND_RUN.replace(
                "        assert await", "        task = asyncio.create_task(poll())\n        assert await"
            ),
            "",
            id="task-may-outlive-the-coroutine",
        ),
        pytest.param(
            _HAND_RUN.replace("test_reply()", "test_reply(queue)"),
            "import pytest\n\n@pytest.fixture\nasync def queue(): ...\n",
            id="async-fixture-in-conftest",
        ),
        pytest.param(
            _HAND_RUN.replace(
                "def test_reply()", "@pytest.fixture\nasync def queue(): ...\n\n\ndef test_reply(queue)"
            ).replace("import asyncio\n", "import asyncio\nimport pytest\n"),
            "",
            id="async-fixture-in-the-module",
        ),
        pytest.param(
            _HAND_RUN.replace("test_reply()", "test_reply(client)"),
            "import pytest\n\n@pytest.fixture\nasync def worker(): ...\n\n@pytest.fixture\ndef client(worker): ...\n",
            id="async-fixture-behind-a-sync-one",
        ),
        pytest.param(
            _HAND_RUN.replace("test_reply()", "test_reply(queue)"),
            "import pytest\n\n@pytest.fixture(name='queue')\nasync def _queue(): ...\n",
            id="renamed-async-fixture",
        ),
        pytest.param(_HAND_RUN + "\n\ndef start():\n    return asyncio.Task(poll())\n", "", id="helper-builds-a-task"),
        pytest.param(
            _HAND_RUN + "\n\ndef start():\n    return asyncio.create_task(poll())\n", "", id="helper-starts-a-task"
        ),
    ],
)
def test_reports_without_a_fix_when_the_event_loop_matters(tmp_path: Path, source: str, conftest: str) -> None:
    [finding] = _analyze(tmp_path, source, conftest=conftest)
    assert finding.fixes == ()


def test_fixes_beside_names_that_only_look_like_tasks_or_fixtures(tmp_path: Path) -> None:
    source = _HAND_RUN.replace("import asyncio\n", "import asyncio\nimport pytest\nfrom app.todo import Task\n") + (
        "\n\n@pytest.mark.usefixtures('db')\nasync def test_todo() -> None:\n    assert Task(1)\n"
    )
    [finding] = _analyze(tmp_path, source)
    assert len(finding.fixes) == 1


def test_fixes_a_test_that_requests_a_sync_fixture(tmp_path: Path) -> None:
    conftest = "import pytest\n\n@pytest.fixture\ndef queue(): ...\n"
    [finding] = _analyze(tmp_path, _HAND_RUN.replace("test_reply()", "test_reply(queue)"), conftest=conftest)
    assert len(finding.fixes) == 1
