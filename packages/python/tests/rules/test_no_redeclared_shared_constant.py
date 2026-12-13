from pathlib import Path

import pytest
from sarj_rule_contracts.examples import verify_native_rule

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rules.no_redeclared_shared_constant import NoRedeclaredSharedConstant


_CONSTANTS = """\
from typing import Final

MILLISECONDS_PER_SECOND = 1_000
NANOSECONDS_PER_SECOND = 1_000_000_000
NANOSECONDS_PER_MILLISECOND = 1_000_000
PERCENT_SCALE: Final = 100.0
_PRIVATE_LIMIT = 30
"""


def test_documented_examples() -> None:
    verify_native_rule(NoRedeclaredSharedConstant, analyze)


def _project(root: Path, files: dict[str, str]) -> list[tuple[str, int]]:
    tree = {
        "pyproject.toml": '[project]\nname = "example"\n',
        "shop/__init__.py": '"""Shop."""\n',
        "shop/common/__init__.py": '"""Shared."""\n',
        "shop/common/constants.py": _CONSTANTS,
        "shop/common/clock.py": "def now() -> float:\n    return 0.0\n",
        **files,
    }
    paths: list[Path] = []
    for name, source in tree.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        paths.append(path)
    return sorted(
        (item.path.relative_to(root).as_posix(), item.line) for item in analyze([NoRedeclaredSharedConstant.id], paths)
    )


@pytest.mark.parametrize(
    "source",
    [
        "_NANOSECONDS_PER_SECOND = 1_000_000_000\n",
        "from typing import Final\n\n_MILLISECONDS_PER_SECOND: Final = 1000\n",
        "_MS_PER_SECOND = 1000\n",
        "_NS_PER_MS = 1_000_000\n",
        "MILLISECONDS_PER_SECOND = 1000\n",
    ],
    ids=["private-copy", "final-annotation", "abbreviated-unit", "abbreviated-both", "public-copy"],
)
def test_reports_a_copy_inside_the_constants_package(tmp_path: Path, source: str) -> None:
    module = "import math\n\n" + source

    assert _project(tmp_path, {"shop/common/timing.py": module}) == [("shop/common/timing.py", module.count("\n"))]


def test_reports_a_copy_in_a_package_that_already_imports_the_constants_package(tmp_path: Path) -> None:
    source = "from shop.common.clock import now\n\n_MS_PER_SECOND = 1000\n"

    assert _project(tmp_path, {"agent/__init__.py": "", "agent/timing.py": source}) == [("agent/timing.py", 3)]


@pytest.mark.parametrize(
    "source",
    [
        "from shop.common.constants import MILLISECONDS_PER_SECOND\n\nTIMEOUT_MS = 5 * MILLISECONDS_PER_SECOND\n",
        "_MILLISECONDS_PER_SECOND = 1000.0\n",
        "_SECONDS_PER_MINUTE = 60\n",
        "_PRIVATE_LIMIT = 30\n",
        "_MS_PER_SECOND = 100\n",
        "_ms_per_second = 1000\n",
        "def scale() -> int:\n    MS_PER_SECOND = 1000\n    return MS_PER_SECOND\n",
    ],
    ids=["imported", "different-type", "not-shared", "private-original", "different-value", "lower-case", "local"],
)
def test_keeps_constants_that_do_not_repeat_a_shared_constant(tmp_path: Path, source: str) -> None:
    assert _project(tmp_path, {"shop/common/timing.py": "import math\n\n" + source}) == []


def test_keeps_a_copy_in_a_package_that_does_not_import_the_constants_package(tmp_path: Path) -> None:
    files = {"model/__init__.py": "", "model/timing.py": "import math\n\n_MS_PER_SECOND = 1000\n"}

    assert _project(tmp_path, files) == []


def test_keeps_test_modules(tmp_path: Path) -> None:
    assert _project(tmp_path, {"tests/test_timing.py": "import math\n\n_MS_PER_SECOND = 1000\n"}) == []
