from pathlib import Path

import pytest

from sarj_python_lint._autofix import fix_source
from sarj_python_lint.rules.no_loguru_diagnose_default import NoLoguruDiagnoseDefault


_IMPORTS = "import sys\nfrom pathlib import Path\nfrom loguru import logger\n"


def _reported_lines(source: str, path: str = "app/logs.py") -> list[int]:
    return [finding.line for finding in NoLoguruDiagnoseDefault().check(Path(path), source)]


@pytest.mark.parametrize(
    "call",
    [
        "logger.add(sys.stdout)",
        "logger.add(sink=sys.stderr)",
        'logger.add(sys.stderr, format="{time} {message}")',
        'logger.add("app.log", rotation="100 MB")',
        'logger.add(f"{day}.log")',
        'logger.add(LOGS / "app.log")',
        'logger.add(Path("app.log"))',
        "logger.add(str(logfile))",
        "logger.add(write_line, serialize=True)",
    ],
)
def test_a_sink_that_prints_exceptions_needs_an_explicit_diagnose(call: str) -> None:
    assert _reported_lines(f"{_IMPORTS}{call}\n") == [4]


@pytest.mark.parametrize(
    "call",
    [
        "logger.add(sys.stdout, diagnose=False)",
        "logger.add(sys.stdout, diagnose=True)",
        "logger.add(sys.stdout, diagnose=debug)",
        "logger.add(sys.stdout, **options)",
        "logger.add(write_line)",
        "logger.add(write_line, serialize=False)",
        "logger.add(write_line, serialize=as_json)",
        "logger.add(lines.append)",
        'logger.add(sys.stdout, format=lambda _: "{message}")',
        "logger.add(sys.stdout, format=make_format)",
        "logger.add(write_line, format=make_format, serialize=True)",
        "names.add(sys.stdout)",
        "logger.bind(sink=sys.stdout)",
        "logger.add(sys.stdout)  # sarj-noqa: SARJ847 -- local tool",
    ],
)
def test_a_sink_that_may_leave_the_values_out_is_accepted(call: str) -> None:
    assert _reported_lines(f"{_IMPORTS}{call}\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "import sys\nfrom app.events import logger\nlogger.add(sys.stdout)\n",
        "import sys\nlogger.add(sys.stdout)  # loguru\n",
        "import sys\nfrom loguru import logger\nlogger = other\nlogger.add(sys.stdout)\n",
        "import sys\nfrom loguru import logger\ndef start(logger):\n    logger.add(sys.stdout)\n",
        "# @generated\nimport sys\nfrom loguru import logger\nlogger.add(sys.stdout)\n",
        "from loguru import logger\nlogger.add(\n",
    ],
)
def test_other_loggers_and_unreadable_files_are_not_checked(source: str) -> None:
    assert _reported_lines(source) == []


def test_module_and_alias_imports_are_followed() -> None:
    assert _reported_lines("import sys\nimport loguru\nloguru.logger.add(sys.stdout)\n") == [3]
    assert _reported_lines("import sys\nfrom loguru import logger as log\nlog.add(sys.stdout)\n") == [3]


def test_a_format_kept_in_a_text_constant_prints_the_exception() -> None:
    source = f'{_IMPORTS}LINE = "{{message}}"\nlogger.add(sys.stdout, format=LINE)\n'

    assert _reported_lines(source) == [5]


def test_a_format_name_that_may_hold_a_function_is_accepted(subtests: pytest.Subtests) -> None:
    for other_binding in (
        "def start(LINE): ...",
        "def LINE(record): ...",
        "from app.formats import LINE",
        "LINE, width = formats()",
        "LINE = make_format",
        "LINE = None",
    ):
        with subtests.test(other_binding):
            source = f'{_IMPORTS}LINE = "{{message}}"\n{other_binding}\nlogger.add(sys.stdout, format=LINE)\n'
            assert _reported_lines(source) == []


@pytest.mark.parametrize("path", ["tests/test_logs.py", "app/tests/conftest.py"])
def test_a_sink_in_a_test_is_accepted(path: str) -> None:
    assert _reported_lines(f"{_IMPORTS}logger.add(sys.stdout)\n", path) == []


@pytest.mark.parametrize(
    ("call", "fixed"),
    [
        ("logger.add(sys.stdout)", "logger.add(sys.stdout, diagnose=False)"),
        (
            'logger.add(\n    sys.stdout,\n    level="é",\n)',
            'logger.add(\n    sys.stdout,\n    level="é", diagnose=False,\n)',
        ),
        ('logger.add(sys.stdout, level=("INFO"))', 'logger.add(sys.stdout, level=("INFO"))'),
        ("logger.add(\n    sys.stdout  # console\n)", "logger.add(\n    sys.stdout  # console\n)"),
    ],
)
def test_the_fix_adds_the_option_only_where_the_position_is_certain(call: str, fixed: str) -> None:
    result = fix_source(Path("app/logs.py"), f"{_IMPORTS}{call}\n", rule_ids=[NoLoguruDiagnoseDefault.id])

    assert result == f"{_IMPORTS}{fixed}\n"
