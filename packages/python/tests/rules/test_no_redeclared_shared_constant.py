from pathlib import Path

import pytest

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


_ORDER_CODE = '_ORDER_CODE = re.compile(r"ORD-[0-9]{4}-[A-Z]{2}[0-9]{6}")\n'


def _with_regex(root: Path, source: str, files: dict[str, str] | None = None) -> list[tuple[str, int]]:
    return _project(
        root,
        {
            "shop/orders.py": f"import re\n\n{_ORDER_CODE}",
            "shop/mail.py": f"import re\n\n{source}",
            **(files or {}),
        },
    )


@pytest.mark.parametrize(
    "source",
    [
        _ORDER_CODE,
        _ORDER_CODE.removeprefix("_"),
        _ORDER_CODE.replace(" = ", ": Final = "),
        _ORDER_CODE.replace('r"', '"'),
    ],
    ids=["private-copy", "public-copy", "final-annotation", "not-a-raw-string"],
)
def test_warns_on_each_module_that_compiles_the_same_pattern(tmp_path: Path, source: str) -> None:
    assert _with_regex(tmp_path, source) == [("shop/mail.py", 3), ("shop/orders.py", 3)]


@pytest.mark.parametrize(
    "source",
    [
        _ORDER_CODE.replace("_ORDER_CODE", "_INVOICE_CODE"),
        _ORDER_CODE.replace("{6}", "{8}"),
        _ORDER_CODE.replace('")', '", re.IGNORECASE)'),
        _ORDER_CODE.replace('")', '", flags=re.IGNORECASE)'),
        _ORDER_CODE.replace('r"', 'rb"'),
        f"def code() -> object:\n    {_ORDER_CODE}    return _ORDER_CODE\n",
        _ORDER_CODE.replace("re.compile", "str"),
    ],
    ids=["another-name", "another-pattern", "flags", "keyword-flags", "bytes", "local", "not-a-regex"],
)
def test_keeps_a_pattern_that_differs_from_the_other_module(tmp_path: Path, source: str) -> None:
    assert _with_regex(tmp_path, source) == []


def test_keeps_a_short_pattern_two_modules_share_by_chance(tmp_path: Path) -> None:
    source = 'import re\n\n_WORD = re.compile(r"[a-z]+")\n'

    assert _project(tmp_path, {"shop/orders.py": source, "shop/mail.py": source}) == []


@pytest.mark.parametrize("folder", ["tests", "scripts", "migrations"])
def test_keeps_a_pattern_copied_into_a_one_off_directory(tmp_path: Path, folder: str) -> None:
    copy = {f"{folder}/check_orders.py": f"import re\n\n{_ORDER_CODE}"}

    assert _with_regex(tmp_path, "", copy) == []


def test_keeps_a_pattern_copied_between_packages_nothing_links(tmp_path: Path) -> None:
    module = f"import re\n\n{_ORDER_CODE}"
    files = {
        name: source
        for package in ("billing", "warehouse")
        for name, source in {
            f"{package}/pyproject.toml": f'[project]\nname = "{package}"\nversion = "1"\ndependencies = []\n',
            f"{package}/{package}/__init__.py": "",
            f"{package}/{package}/codes.py": module,
        }.items()
    }
    linked = {"warehouse/pyproject.toml": files["warehouse/pyproject.toml"].replace("[]", '["billing"]')}

    assert _project(tmp_path / "apart", files) == []
    assert _project(tmp_path / "linked", files | linked) == [
        ("billing/billing/codes.py", 3),
        ("warehouse/warehouse/codes.py", 3),
    ]


def test_names_the_other_module_without_a_line_that_moves(tmp_path: Path) -> None:
    modules = [tmp_path / "shop" / name for name in ("mail.py", "orders.py")]
    modules[0].parent.mkdir()
    for module in modules:
        module.write_text(f"import re\n\n{_ORDER_CODE}", encoding="utf-8")

    first, second = analyze([NoRedeclaredSharedConstant.id], modules)

    assert "`shop/orders.py`" in first.message
    assert "`shop/mail.py`" in second.message


def test_honours_a_suppressed_copy(tmp_path: Path) -> None:
    source = _ORDER_CODE.replace("\n", "  # sarj-noqa: SARJ630 -- This service must not import the shop.\n")

    assert _with_regex(tmp_path, source) == [("shop/orders.py", 3)]
