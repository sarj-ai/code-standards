from typing import TYPE_CHECKING, Final

import pytest
from sarj_rule_contracts.examples import verify_native_rule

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
    root: Path, source: str = _MARKED, *, config: str = _AUTO, config_name: str = "pyproject.toml", conftest: str = ""
) -> list[Diagnostic]:
    tests = root / "tests"
    tests.mkdir(exist_ok=True)
    (root / config_name).write_text(config, encoding="utf-8")
    (tests / "conftest.py").write_text(conftest, encoding="utf-8")
    target = tests / "test_reply.py"
    target.write_text(source, encoding="utf-8", newline="")
    return analyze([NoAsyncioMarkInAutoMode.id], [target])


def test_documented_examples() -> None:
    assert verify_native_rule(NoAsyncioMarkInAutoMode, analyze) == 3


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param(_MARKED, f"import pytest\n\n\n{_TEST}", id="bare"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio()\n"), f"import pytest\n\n\n{_TEST}", id="empty-call"),
        pytest.param(_MARKED.replace("\n", "\r\n"), f"import pytest\n\n\n{_TEST}".replace("\n", "\r\n"), id="crlf"),
        pytest.param(
            f"import pytest\n\n\n@pytest.mark.slow\n@pytest.mark.asyncio\n@pytest.mark.db\n{_TEST}",
            f"import pytest\n\n\n@pytest.mark.slow\n@pytest.mark.db\n{_TEST}",
            id="between-other-marks",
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
    ],
)
def test_deletes_the_redundant_mark(tmp_path: Path, before: str, after: str) -> None:
    [finding] = _analyze(tmp_path, before)
    assert (finding.code, finding.severity) == ("SARJ805", Severity.WARNING)
    assert apply_fixes(before, finding.fixes) == after
    assert _analyze(tmp_path, after) == []


@pytest.mark.parametrize(
    "source",
    [
        pytest.param(_MARKED.replace("asyncio\n", "asyncio  # slow loop\n"), id="same-line"),
        pytest.param(_MARKED.replace("@", "# Needs its own loop.\n@"), id="line-above"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio\n# Covers a lost reply.\n"), id="line-below"),
        pytest.param(_MARKED.replace("asyncio\n", "asyncio(\n)\n"), id="several-lines"),
    ],
)
def test_reports_without_a_fix(tmp_path: Path, source: str) -> None:
    [finding] = _analyze(tmp_path, source)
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
            "import pytest\n\nfrom app.testing import Base\n\n\nclass TestReply(Base):\n"
            "    @pytest.mark.asyncio\n    async def test_reply(self):\n        pass\n",
            id="class-may-inherit-a-mark",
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
        *(
            pytest.param(_MARKED.replace("\n\n\n", f"\n{line}\n\n\n"), id=line)
            for line in (
                "from app.testing import SESSION; pytestmark = SESSION",
                "from app.testing import SESSION; pytestmark = [pytest.mark.db, SESSION]",
                "from app.testing import pytestmark",
                "from app.testing import *",
                "CASES = [pytest.param(1, marks=pytest.mark.asyncio(loop_scope='session'))]",
                "SESSION = pytest.mark.asyncio(loop_scope='session')",
                "pytestmark = []; pytestmark += marks()",
            )
        ),
        pytest.param(
            f"{_MARKED}\n\ndef pytest_generate_tests(metafunc):\n    metafunc.definition.get_closest_marker('asyncio')\n",
            id="module-reads-the-mark",
        ),
    ],
)
def test_keeps_a_mark_that_says_something(tmp_path: Path, source: str) -> None:
    assert _analyze(tmp_path, source) == []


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
        pytest.param("list(item.iter_markers())", 0, id="every-mark"),
        pytest.param("item.get_closest_marker(name)", 0, id="unknown-name"),
        pytest.param("'asyncio' in item.keywords", 0, id="keywords"),
        pytest.param("item.add_marker(pytest.mark.asyncio(loop_scope='session'))", 0, id="added-last"),
        pytest.param("item.add_marker(SESSION)", 0, id="added-unknown"),
        pytest.param("(", 0, id="malformed"),
        pytest.param("item.get_closest_marker('slow')", 1, id="other-mark"),
        pytest.param("item.add_marker(pytest.mark.asyncio(loop_scope='session'), append=False)", 1, id="added-first"),
        pytest.param("item.add_marker(pytest.mark.slow)", 1, id="added-other"),
        pytest.param("{'asyncio': asyncio.SelectorEventLoop}", 1, id="loop-factory-name"),
    ],
)
def test_a_conftest_that_reads_marks_keeps_them(tmp_path: Path, conftest: str, findings: int) -> None:
    assert len(_analyze(tmp_path, conftest=conftest)) == findings
