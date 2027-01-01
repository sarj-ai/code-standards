from pathlib import Path

import pytest

from sarj_python_lint.__main__ import analyze
from sarj_python_lint.rule_base import Diagnostic, Severity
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


_PRIORITY = """\
from typing import Final

CAPTION_PRIORITY: Final = ("en-GB", "en-US", "de-DE", "fr-FR", "es-ES")


def preferred_caption(available: frozenset[str]) -> str | None:
    return next((locale for locale in CAPTION_PRIORITY if locale in available), None)
"""
_PREVIEW = """\
from typing import Final

_CAPTION_PRIORITY: Final[tuple[str, ...]] = ("en-GB", "en-US", "de-DE", "fr-FR", "es-ES")


def preview_order(available: frozenset[str]) -> list[str]:
    return [locale for locale in _CAPTION_PRIORITY if locale in available]
"""
_SUFFIXES = """\
from typing import Final

AUDIO_SUFFIXES: Final = frozenset({".aac", ".flac", ".m4a", ".mp3", ".ogg", ".wav"})


def audio_picker_hint() -> str:
    return ", ".join(sorted(AUDIO_SUFFIXES))
"""


def _check_preview(root: Path, sibling: str) -> list[Diagnostic]:
    (root / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    (root / "captions.py").write_text(sibling, encoding="utf-8")
    preview = root / "preview.py"
    preview.write_text(_PREVIEW, encoding="utf-8")
    return analyze([NoRedeclaredSharedConstant.id], [preview])


def test_warns_when_only_the_file_copying_a_sibling_is_checked(tmp_path: Path) -> None:
    (finding,) = _check_preview(tmp_path, _PRIORITY)

    assert finding.path == tmp_path / "preview.py"
    assert (finding.line, finding.code, finding.severity) == (3, "SARJ630", Severity.WARNING)
    assert "captions.py" in finding.message


def test_ignores_an_unparseable_sibling(tmp_path: Path) -> None:
    assert _check_preview(tmp_path, _PRIORITY + "\ninvalid syntax\n") == []


@pytest.mark.parametrize("brackets", ["{}", "()", "[]"])
def test_warns_on_frozensets_even_when_the_order_changes(tmp_path: Path, brackets: str) -> None:
    accepts = (
        f'_AUDIO_SUFFIXES = frozenset({brackets[0]}".wav", ".mp3", ".aac", ".flac", ".ogg", ".m4a"{brackets[1]})\n'
        "def accepts_audio(suffix: str) -> bool:\n"
        "    return suffix.casefold() in _AUDIO_SUFFIXES\n"
    )

    assert _project(tmp_path, {"shop/picker.py": _SUFFIXES, "shop/audio.py": accepts}) == [
        ("shop/audio.py", 1),
        ("shop/picker.py", 3),
    ]


@pytest.mark.parametrize(
    "source", ["from shop.common.captions import preferred_caption", "import shop.common.captions"]
)
def test_warns_only_in_the_importer_across_directories(tmp_path: Path, source: str) -> None:
    files = {"shop/common/captions.py": _PRIORITY, "shop/preview.py": f"{source}\n{_PREVIEW}"}

    assert _project(tmp_path, files) == [("shop/preview.py", 4)]


@pytest.mark.parametrize(
    "source",
    [
        _PREVIEW.replace('"en-GB", "en-US"', '"en-US", "en-GB"'),
        _PREVIEW.replace('"es-ES"', '"es-MX"'),
        _PREVIEW.replace("_CAPTION_PRIORITY", "_AUDIO_PRIORITY"),
        _PREVIEW.replace(" = (", " = frozenset((").replace('"es-ES")', '"es-ES"))'),
        _PREVIEW.partition("def preview_order")[0],
        _PREVIEW.replace("preview_order(", "preview_order(_CAPTION_PRIORITY, "),
        _PREVIEW + "_CAPTION_PRIORITY = ()\n",
        "# @generated\n" + _PREVIEW,
    ],
    ids=["order", "value", "name", "kind", "no-read", "parameter", "rebound", "generated"],
)
def test_keeps_unrelated_or_ineligible_tables(tmp_path: Path, source: str) -> None:
    assert _project(tmp_path, {"shop/captions.py": _PRIORITY, "shop/preview.py": source}) == []


@pytest.mark.parametrize(
    "value",
    [
        '("a", "b", "c", "a")',
        '("a", "b", "c", "d", 1)',
        '("a", "b", "c", "d", prefix)',
        '["a", "b", "c", "d"]',
        '{"a", "b", "c", "d"}',
        'frozenset("abcd")',
    ],
)
def test_keeps_short_mixed_dynamic_and_mutable_tables(tmp_path: Path, value: str) -> None:
    source = f"from typing import Final\nKEYS: Final = {value}\nCOUNT = len(KEYS)\n"
    assert _project(tmp_path, {"shop/imports.py": source, "shop/exports.py": source}) == []


@pytest.mark.parametrize("binding", ["frozenset = list", "from .factory import frozenset", "from .factory import *"])
def test_keeps_a_shadowed_frozenset(tmp_path: Path, binding: str) -> None:
    source = f"{binding}\n{_SUFFIXES}"
    assert _project(tmp_path, {"shop/picker.py": _SUFFIXES, "shop/audio.py": source}) == []


def test_ignores_lowercase_module_variables(tmp_path: Path) -> None:
    files = {"shop/captions.py": _PRIORITY, "shop/preview.py": _PREVIEW}
    lowercase = {
        path: source.replace("_CAPTION_PRIORITY", "caption_priority").replace("CAPTION_PRIORITY", "caption_priority")
        for path, source in files.items()
    }
    assert _project(tmp_path, lowercase) == []


def test_warns_at_exactly_four_strings_even_when_frozenset_is_rebound(tmp_path: Path) -> None:
    source = "import re\nfrozenset = list\nKEYS = ('a', 'b', 'c', 'd')\nNAMES = re.compile('|'.join(KEYS))\n"
    assert _project(tmp_path, {"shop/imports.py": source, "shop/exports.py": source}) == [
        ("shop/exports.py", 3),
        ("shop/imports.py", 3),
    ]


def test_ignores_a_relative_import_with_an_absolute_module_name(tmp_path: Path) -> None:
    preview = "from .shop.captions import preferred_caption\n" + _PREVIEW
    assert _project(tmp_path, {"shop/captions.py": _PRIORITY, "web/preview.py": preview}) == []


def test_names_the_same_peer_whichever_files_are_checked(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "example"\n', encoding="utf-8")
    paths = [tmp_path / name for name in ("a.py", "b.py", "c.py")]
    for path in paths:
        path.write_text(_PRIORITY, encoding="utf-8")

    def message(checked: list[Path]) -> list[str]:
        findings = analyze([NoRedeclaredSharedConstant.id], checked)
        return [finding.message for finding in findings if finding.path.name == "b.py"]

    (expected,) = message(paths)
    assert "a.py" in expected
    assert message(paths[::-1]) == message(paths[1:]) == [expected]


def test_ignores_files_that_cannot_be_imported_by_name(tmp_path: Path) -> None:
    assert _project(tmp_path, {"shop/show-captions.py": _PRIORITY, "shop/show-preview.py": _PREVIEW}) == []


@pytest.mark.parametrize("folder", ["tests", "scripts", "migrations", "Patches/v2", "alembic/versions"])
def test_skips_tables_in_one_off_modules(tmp_path: Path, folder: str) -> None:
    assert _project(tmp_path, {f"{folder}/captions.py": _PRIORITY, f"{folder}/preview.py": _PREVIEW}) == []


def test_keeps_a_standalone_script_with_inline_metadata(tmp_path: Path) -> None:
    script = '# /// script\n# requires-python = ">=3.12"\n# ///\n' + _PREVIEW
    assert _project(tmp_path, {"shop/captions.py": _PRIORITY, "shop/preview.py": script}) == []


def test_treats_quoted_script_metadata_as_a_string(tmp_path: Path) -> None:
    source = '"""Example\n# /// script\n# dependencies = []\n# ///\n"""\n' + _PRIORITY
    assert len(_check_preview(tmp_path, source)) == 1


def test_keeps_independent_integrations_in_the_same_package(tmp_path: Path) -> None:
    assert _project(tmp_path, {"shop/speaker/audio.py": _SUFFIXES, "shop/player/audio.py": _SUFFIXES}) == []


@pytest.mark.parametrize("source", ["", "from shop import picker\n", "import shop.common.clock\n"])
def test_keeps_two_private_frozensets_without_a_direct_import(tmp_path: Path, source: str) -> None:
    private = _SUFFIXES.replace("AUDIO_SUFFIXES", "_AUDIO_SUFFIXES")
    assert _project(tmp_path, {"shop/picker.py": private, "shop/audio.py": source + private}) == []


def test_warns_on_a_private_frozenset_in_a_module_importing_its_peer(tmp_path: Path) -> None:
    private = _SUFFIXES.replace("AUDIO_SUFFIXES", "_AUDIO_SUFFIXES")
    source = "from shop.picker import audio_picker_hint\n" + private
    assert _project(tmp_path, {"shop/picker.py": private, "shop/audio.py": source}) == [("shop/audio.py", 4)]


def test_warns_on_private_tuples_with_the_same_order_in_siblings(tmp_path: Path) -> None:
    private = _PRIORITY.replace("CAPTION_PRIORITY", "_CAPTION_PRIORITY")
    assert _project(tmp_path, {"shop/captions.py": private, "shop/preview.py": _PREVIEW}) == [
        ("shop/captions.py", 3),
        ("shop/preview.py", 3),
    ]


def test_suppression_only_covers_one_declaration(tmp_path: Path) -> None:
    source = _PREVIEW.replace('"es-ES")', '"es-ES")  # sarj-noqa: SARJ630 -- Deliberately pinned preview order.')
    assert _project(tmp_path, {"shop/captions.py": _PRIORITY, "shop/preview.py": source}) == [("shop/captions.py", 3)]
